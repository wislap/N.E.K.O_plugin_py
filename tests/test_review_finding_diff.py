from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot, ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.services.review_evidence_service import (
    ReviewEvidenceFindingInput,
    ReviewEvidenceReport,
    ReviewEvidenceService,
)
from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


def finding(
    rule_id: str,
    message: str,
    *,
    line: int,
    fingerprint: str | None,
) -> ReviewEvidenceFindingInput:
    return ReviewEvidenceFindingInput(
        tool="ruff",
        rule_id=rule_id,
        severity=ReviewCommentSeverity.MINOR,
        target_path="plugin/main.py",
        start_line=line,
        end_line=line,
        message=message,
        fingerprint=fingerprint,
    )


async def record(
    db: AsyncSession,
    snapshot: PluginSubmissionSnapshot,
    *,
    external_run_id: str,
    status: ReviewEvidenceStatus,
    findings: tuple[ReviewEvidenceFindingInput, ...],
    config_version: str = "ruff-v1",
) -> None:
    await ReviewEvidenceService().record_completed_report(
        db,
        snapshot=snapshot,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-worker",
            external_run_id=external_run_id,
            commit_sha=snapshot.resolved_commit or "",
            status=status,
            config_version=config_version,
            details_url=None,
            completed_at=datetime.now(timezone.utc),
            findings=findings,
        ),
    )


async def create_submission(
    client: AsyncClient,
    *,
    owner: str,
) -> tuple[int, int]:
    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner),
        json={
            "repo_url": "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_finding_diff",
            "plugin_name": "Finding Diff",
            "plugin_slug": "finding_diff",
            "description": "Revision finding comparison fixture.",
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
        },
    )
    assert draft.status_code == 201
    submission_id = draft.json()["id"]
    submitted = await client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=auth(owner),
        json={"note": "ready"},
    )
    assert submitted.status_code == 200
    return submission_id, submitted.json()["current_snapshot_id"]


async def test_revision_diff_classifies_new_persistent_and_resolved_without_exposing_fingerprints(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(db_session, "diff_owner", "diff-owner@example.com")
    reviewer = await create_test_user(
        db_session, "diff_reviewer", "diff-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, first_snapshot_id = await create_submission(
        client,
        owner=owner.username,
    )
    first = await db_session.get(PluginSubmissionSnapshot, first_snapshot_id)
    assert first is not None
    await record(
        db_session,
        first,
        external_run_id="diff-first",
        status=ReviewEvidenceStatus.FAILED,
        findings=(
            finding("F401", "Imported name is unused", line=4, fingerprint="old-line-4"),
            finding("E722", "Do not use bare except", line=8, fingerprint=None),
        ),
    )

    revision = await client.post(
        f"/api/v1/review/submissions/{submission_id}/revision",
        headers=auth(owner.username),
        json={
            "base_snapshot_id": first_snapshot_id,
            "resolved_commit": "b" * 40,
            "note": "fix one issue",
        },
    )
    assert revision.status_code == 200
    second_snapshot_id = revision.json()["current_snapshot_id"]
    second = await db_session.get(PluginSubmissionSnapshot, second_snapshot_id)
    assert second is not None
    await record(
        db_session,
        second,
        external_run_id="diff-second",
        status=ReviewEvidenceStatus.FAILED,
        config_version="ruff-v2",
        findings=(
            finding("F401", "Imported name is unused", line=40, fingerprint="new-line-40"),
            finding("I001", "Import block is unsorted", line=1, fingerprint="new-import"),
        ),
    )

    author_url = (
        f"/api/v1/review/submissions/{submission_id}/snapshots/"
        f"{second_snapshot_id}/finding-diff"
    )
    admin_url = (
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/"
        f"{second_snapshot_id}/finding-diff"
    )
    author_response = await client.get(author_url, headers=auth(owner.username))
    admin_response = await client.get(admin_url, headers=auth(reviewer.username))

    assert author_response.status_code == 200
    assert admin_response.status_code == 200
    body = author_response.json()
    assert body["previous_revision_number"] == 1
    assert body["current_revision_number"] == 2
    assert body["checks"][0]["comparison"] == "comparable"
    assert body["checks"][0]["config_changed"] is True
    assert [item["rule_id"] for item in body["checks"][0]["new_findings"]] == ["I001"]
    assert [item["rule_id"] for item in body["checks"][0]["persistent_findings"]] == ["F401"]
    assert [item["rule_id"] for item in body["checks"][0]["resolved_findings"]] == ["E722"]
    assert "fingerprint" not in str(body)
    assert admin_response.json() == body


async def test_first_revision_and_unavailable_current_do_not_claim_findings_were_resolved(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session, "diff_unavailable", "diff-unavailable@example.com"
    )
    submission_id, first_snapshot_id = await create_submission(
        client,
        owner=owner.username,
    )
    first = await db_session.get(PluginSubmissionSnapshot, first_snapshot_id)
    assert first is not None
    await record(
        db_session,
        first,
        external_run_id="diff-unavailable-first",
        status=ReviewEvidenceStatus.FAILED,
        findings=(finding("F401", "Unused import", line=2, fingerprint="first"),),
    )
    first_response = await client.get(
        f"/api/v1/review/submissions/{submission_id}/snapshots/"
        f"{first_snapshot_id}/finding-diff",
        headers=auth(owner.username),
    )
    assert first_response.status_code == 200
    assert first_response.json()["checks"][0]["comparison"] == "first_revision"
    assert first_response.json()["checks"][0]["resolved_findings"] == []

    revision = await client.post(
        f"/api/v1/review/submissions/{submission_id}/revision",
        headers=auth(owner.username),
        json={
            "base_snapshot_id": first_snapshot_id,
            "resolved_commit": "c" * 40,
            "note": "retry",
        },
    )
    second_snapshot_id = revision.json()["current_snapshot_id"]
    second = await db_session.get(PluginSubmissionSnapshot, second_snapshot_id)
    assert second is not None
    await record(
        db_session,
        second,
        external_run_id="diff-unavailable-error",
        status=ReviewEvidenceStatus.ERROR,
        findings=(),
    )
    unavailable = await client.get(
        f"/api/v1/review/submissions/{submission_id}/snapshots/"
        f"{second_snapshot_id}/finding-diff",
        headers=auth(owner.username),
    )
    assert unavailable.status_code == 200
    check = unavailable.json()["checks"][0]
    assert check["comparison"] == "current_unavailable"
    assert check["new_findings"] == []
    assert check["persistent_findings"] == []
    assert check["resolved_findings"] == []


async def test_passing_revision_reports_all_previous_findings_as_resolved(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(db_session, "diff_pass", "diff-pass@example.com")
    submission_id, first_snapshot_id = await create_submission(
        client,
        owner=owner.username,
    )
    first = await db_session.get(PluginSubmissionSnapshot, first_snapshot_id)
    assert first is not None
    await record(
        db_session,
        first,
        external_run_id="diff-pass-first",
        status=ReviewEvidenceStatus.FAILED,
        findings=(
            finding("F401", "Unused import", line=2, fingerprint="pass-first"),
            finding("I001", "Imports unsorted", line=1, fingerprint="pass-second"),
        ),
    )
    revision = await client.post(
        f"/api/v1/review/submissions/{submission_id}/revision",
        headers=auth(owner.username),
        json={
            "base_snapshot_id": first_snapshot_id,
            "resolved_commit": "d" * 40,
            "note": "all fixed",
        },
    )
    second_snapshot_id = revision.json()["current_snapshot_id"]
    second = await db_session.get(PluginSubmissionSnapshot, second_snapshot_id)
    assert second is not None
    await record(
        db_session,
        second,
        external_run_id="diff-pass-second",
        status=ReviewEvidenceStatus.PASSED,
        findings=(),
    )

    response = await client.get(
        f"/api/v1/review/submissions/{submission_id}/snapshots/"
        f"{second_snapshot_id}/finding-diff",
        headers=auth(owner.username),
    )
    assert response.status_code == 200
    check = response.json()["checks"][0]
    assert check["comparison"] == "comparable"
    assert check["new_findings"] == []
    assert check["persistent_findings"] == []
    assert {item["rule_id"] for item in check["resolved_findings"]} == {"F401", "I001"}
