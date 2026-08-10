import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.plugin_submission import PluginSubmissionSnapshot, ReviewCommentSeverity
from app.models.review_evidence import (
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
)
from app.services.review_evidence_service import (
    ReviewEvidenceConflictError,
    ReviewEvidenceFindingInput,
    ReviewEvidenceReport,
    ReviewEvidenceService,
)
from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def create_submitted_snapshot(
    client: AsyncClient,
    *,
    owner: str,
    slug: str,
    commit_sha: str,
) -> tuple[int, int]:
    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner),
        json={
            "repo_url": f"https://github.com/Project-N-E-K-O/n.e.k.o_plugin_{slug}",
            "plugin_name": "Evidence Plugin",
            "plugin_slug": slug,
            "description": "Evidence foundation test plugin.",
            "resolved_commit": commit_sha,
            "submitted_ref": "main",
        },
    )
    assert draft.status_code == 201
    submission = draft.json()

    submitted = await client.post(
        f"/api/v1/review/submissions/{submission['id']}/submit",
        headers=auth(owner),
        json={"note": "ready"},
    )
    assert submitted.status_code == 200
    return submission["id"], submission["current_snapshot_id"]


def deterministic_report(
    commit_sha: str,
    *,
    completed_at: datetime | None = None,
) -> ReviewEvidenceReport:
    return ReviewEvidenceReport(
        source=ReviewEvidenceSource.DETERMINISTIC,
        provider="github-actions",
        external_run_id="run-123",
        commit_sha=commit_sha,
        status=ReviewEvidenceStatus.FAILED,
        config_version="ruff-v1",
        details_url="https://github.com/Project-N-E-K-O/example/actions/runs/123",
        completed_at=completed_at or datetime(2026, 7, 19, 5, 0, tzinfo=timezone.utc),
        findings=(
            ReviewEvidenceFindingInput(
                tool="ruff",
                rule_id="F401",
                severity=ReviewCommentSeverity.MINOR,
                target_path="plugin/main.py",
                start_line=4,
                end_line=4,
                message="Imported name is unused",
                fingerprint="ruff:F401:plugin/main.py:4",
            ),
        ),
    )


async def test_completed_evidence_is_commit_bound_immutable_and_idempotent(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "evidence_owner", "evidence-owner@example.com")
    commit_sha = "a" * 40
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="evidence_owner",
        slug="evidence_plugin",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None

    service = ReviewEvidenceService()
    report = deterministic_report(commit_sha)
    created = await service.record_completed_report(
        db_session, snapshot=snapshot, report=report
    )
    replayed = await service.record_completed_report(
        db_session, snapshot=snapshot, report=report
    )

    spaced_replay = replace(
        report,
        provider=" github-actions ",
        external_run_id=" run-123 ",
        config_version=" ruff-v1 ",
        details_url=f" {report.details_url} ",
        findings=(
            replace(
                report.findings[0],
                tool=" ruff ",
                message=" Imported name is unused ",
            ),
        ),
    )
    normalized_replay = await service.record_completed_report(
        db_session,
        snapshot=snapshot,
        report=spaced_replay,
    )

    assert replayed.id == created.id
    assert normalized_replay.id == created.id
    assert created.snapshot_id == snapshot_id
    assert created.commit_sha == commit_sha
    assert created.report_digest
    assert len(created.findings) == 1
    assert created.findings[0].rule_id == "F401"

    changed = replace(
        deterministic_report(commit_sha),
        status=ReviewEvidenceStatus.PASSED,
        findings=(),
    )
    with pytest.raises(ValueError, match="external run id"):
        await service.record_completed_report(
            db_session, snapshot=snapshot, report=changed
        )


async def test_migrated_legacy_digest_remains_idempotent(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session, "legacy_digest_owner", "legacy-digest@example.com"
    )
    commit_sha = "f" * 40
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="legacy_digest_owner",
        slug="legacy_digest_plugin",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    service = ReviewEvidenceService()
    report = deterministic_report(commit_sha)
    created = await service.record_completed_report(
        db_session, snapshot=snapshot, report=report
    )
    created.report_digest = service._legacy_report_digest(
        service._canonicalize_report(report)
    )
    await db_session.commit()

    replayed = await service.record_completed_report(
        db_session,
        snapshot=snapshot,
        report=report,
    )

    assert replayed.id == created.id


async def test_pre_diagnostic_evidence_is_enriched_without_creating_a_new_run(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session, "legacy_diagnostic_owner", "legacy-diagnostic@example.com"
    )
    commit_sha = "e" * 40
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="legacy_diagnostic_owner",
        slug="legacy_diagnostic_plugin",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    service = ReviewEvidenceService()
    original = deterministic_report(commit_sha)
    created = await service.record_completed_report(
        db_session, snapshot=snapshot, report=original
    )

    replayed = await service.record_completed_report(
        db_session,
        snapshot=snapshot,
        report=replace(original, diagnostic_code="workflow_not_standard"),
    )

    assert replayed.id == created.id
    assert replayed.diagnostic_code == "workflow_not_standard"


async def test_existing_evidence_rejects_a_different_non_null_diagnostic(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session, "diagnostic_conflict_owner", "diag-conflict@example.com"
    )
    commit_sha = "8" * 40
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="diagnostic_conflict_owner",
        slug="diagnostic_conflict_plugin",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    service = ReviewEvidenceService()
    report = replace(
        deterministic_report(commit_sha),
        diagnostic_code="workflow_not_standard",
    )
    await service.record_completed_report(db_session, snapshot=snapshot, report=report)

    with pytest.raises(ReviewEvidenceConflictError):
        await service.record_completed_report(
            db_session,
            snapshot=snapshot,
            report=replace(report, diagnostic_code="workflow_failed"),
        )


async def test_two_sessions_cannot_backfill_different_evidence_diagnostics(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session, "diagnostic_race_owner", "diag-race@example.com"
    )
    commit_sha = "7" * 40
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="diagnostic_race_owner",
        slug="diagnostic_race_plugin",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    service = ReviewEvidenceService()
    original = deterministic_report(commit_sha)
    created = await service.record_completed_report(
        db_session, snapshot=snapshot, report=original
    )

    sessions = async_sessionmaker(
        db_session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    both_loaded = asyncio.Event()
    loaded_count = 0
    loaded_lock = asyncio.Lock()

    async def replay(diagnostic_code: str) -> str:
        nonlocal loaded_count
        async with sessions() as session:
            stale_snapshot = await session.get(PluginSubmissionSnapshot, snapshot_id)
            stale_evidence = await session.get(ReviewEvidenceRun, created.id)
            assert stale_snapshot is not None
            assert stale_evidence is not None
            assert stale_evidence.diagnostic_code is None
            async with loaded_lock:
                loaded_count += 1
                if loaded_count == 2:
                    both_loaded.set()
            await both_loaded.wait()
            try:
                await service.record_completed_report(
                    session,
                    snapshot=stale_snapshot,
                    report=replace(original, diagnostic_code=diagnostic_code),
                )
            except ReviewEvidenceConflictError:
                return "conflict"
            return diagnostic_code

    outcomes = await asyncio.gather(
        replay("workflow_not_standard"),
        replay("workflow_failed"),
    )

    assert outcomes.count("conflict") == 1
    await db_session.refresh(created)
    assert created.diagnostic_code in {
        "workflow_not_standard",
        "workflow_failed",
    }


async def test_evidence_rejects_a_report_for_a_different_commit(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "commit_owner", "commit-owner@example.com")
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="commit_owner",
        slug="commit_plugin",
        commit_sha="b" * 40,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None

    with pytest.raises(ValueError, match="commit"):
        await ReviewEvidenceService().record_completed_report(
            db_session,
            snapshot=snapshot,
            report=deterministic_report("c" * 40),
        )


async def test_external_evidence_identity_cannot_cross_submission_targets(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "identity_owner",
        "identity-owner@example.com",
    )
    commit_sha = "1" * 40
    _, first_snapshot_id = await create_submitted_snapshot(
        client,
        owner="identity_owner",
        slug="identity_first",
        commit_sha=commit_sha,
    )
    _, second_snapshot_id = await create_submitted_snapshot(
        client,
        owner="identity_owner",
        slug="identity_second",
        commit_sha=commit_sha,
    )
    first = await db_session.get(PluginSubmissionSnapshot, first_snapshot_id)
    second = await db_session.get(PluginSubmissionSnapshot, second_snapshot_id)
    assert first is not None and second is not None
    service = ReviewEvidenceService()
    report = deterministic_report(commit_sha)
    await service.record_completed_report(
        db_session,
        snapshot=first,
        report=report,
    )

    with pytest.raises(ReviewEvidenceConflictError) as caught:
        await service.record_completed_report(
            db_session,
            snapshot=second,
            report=report,
        )

    assert caught.value.diagnostic_code == "review_evidence_conflict"


async def test_github_rerun_attempt_is_distinct_from_legacy_attempt_one_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "rerun_identity_owner",
        "rerun-identity-owner@example.com",
    )
    commit_sha = "3" * 40
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="rerun_identity_owner",
        slug="rerun_identity",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    service = ReviewEvidenceService()
    legacy_attempt = replace(
        deterministic_report(commit_sha),
        external_run_id="31317600000",
    )
    rerun_attempt = replace(
        legacy_attempt,
        external_run_id="31317600000:2",
        status=ReviewEvidenceStatus.PASSED,
        findings=(),
        completed_at=legacy_attempt.completed_at + timedelta(minutes=5),
    )

    first = await service.record_completed_report(
        db_session,
        snapshot=snapshot,
        report=legacy_attempt,
    )
    second = await service.record_completed_report(
        db_session,
        snapshot=snapshot,
        report=rerun_attempt,
    )

    assert second.id != first.id
    assert second.external_run_id == "31317600000:2"
    assert second.status is ReviewEvidenceStatus.PASSED


async def test_reviewer_can_read_evidence_without_exposing_a_write_api(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "api_owner", "api-owner@example.com")
    reviewer = await create_test_user(
        db_session, "api_reviewer", "api-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    commit_sha = "d" * 40
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="api_owner",
        slug="api_plugin",
        commit_sha=commit_sha,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    await ReviewEvidenceService().record_completed_report(
        db_session,
        snapshot=snapshot,
        report=deterministic_report(
            commit_sha,
            completed_at=datetime(
                2026,
                7,
                19,
                13,
                0,
                tzinfo=timezone(timedelta(hours=8)),
            ),
        ),
    )

    forbidden = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
        headers=auth("api_owner"),
    )
    assert forbidden.status_code == 403

    response = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
        headers=auth("api_reviewer"),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["snapshot_id"] == snapshot_id
    assert body["commit_sha"] == commit_sha
    assert len(body["runs"]) == 1
    assert body["runs"][0]["source"] == "deterministic"
    assert body["runs"][0]["status"] == "failed"
    assert body["runs"][0]["completed_at"] == "2026-07-19T05:00:00Z"
    assert body["runs"][0]["findings"][0]["target_path"] == "plugin/main.py"

    no_write_route = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
        headers=auth("api_reviewer"),
        json={},
    )
    assert no_write_route.status_code == 405


async def test_new_snapshot_does_not_inherit_previous_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "revision_owner", "revision-owner@example.com")
    reviewer = await create_test_user(
        db_session, "revision_reviewer", "revision-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, first_snapshot_id = await create_submitted_snapshot(
        client,
        owner="revision_owner",
        slug="revision_plugin",
        commit_sha="e" * 40,
    )
    first_snapshot = await db_session.get(PluginSubmissionSnapshot, first_snapshot_id)
    assert first_snapshot is not None
    await ReviewEvidenceService().record_completed_report(
        db_session,
        snapshot=first_snapshot,
        report=deterministic_report("e" * 40),
    )

    revision = await client.post(
        f"/api/v1/review/submissions/{submission_id}/revision",
        headers=auth("revision_owner"),
        json={
            "base_snapshot_id": first_snapshot_id,
            "resolved_commit": "f" * 40,
            "note": "new snapshot",
        },
    )
    assert revision.status_code == 200
    second_snapshot_id = revision.json()["current_snapshot_id"]
    assert second_snapshot_id != first_snapshot_id

    response = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{second_snapshot_id}/evidence",
        headers=auth("revision_reviewer"),
    )
    assert response.status_code == 200
    assert response.json()["runs"] == []
