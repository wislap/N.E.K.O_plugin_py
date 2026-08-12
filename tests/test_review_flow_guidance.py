from __future__ import annotations

from datetime import datetime

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceStatus
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.services.review_evidence_service import ReviewEvidenceFindingInput
from tests.conftest import create_test_user, grant_permission
from tests.review_test_helpers import record_deterministic_review_evidence

pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


def draft_payload(*, repo_url: str, slug: str) -> dict[str, object]:
    return {
        "repo_url": repo_url,
        "plugin_name": "Flow Guidance Plugin",
        "plugin_slug": slug,
        "description": "Exercises the public review flow guidance contract.",
        "submitted_ref": "main",
        "resolved_commit": "a" * 40,
    }


async def create_draft(
    client: AsyncClient,
    *,
    owner: str,
    repo_url: str,
    slug: str,
) -> dict:
    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner),
        json=draft_payload(repo_url=repo_url, slug=slug),
    )
    assert response.status_code == 201
    return response.json()


async def submit_draft(
    client: AsyncClient,
    *,
    owner: str,
    submission_id: int,
) -> dict:
    response = await client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=auth(owner),
        json={"note": "ready"},
    )
    assert response.status_code == 200
    return response.json()


async def test_create_draft_reuses_the_existing_open_repository_flow(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "duplicate_flow_owner",
        "duplicate-flow@example.com",
    )
    repository = "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_duplicate_flow"
    existing = await create_draft(
        client,
        owner=owner.username,
        repo_url=repository,
        slug="duplicate_flow",
    )

    duplicate = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner.username),
        json=draft_payload(
            repo_url="https://github.com/project-n-e-k-o/n.e.k.o_plugin_duplicate_flow.git",
            slug="duplicate_flow",
        ),
    )

    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == {
        "code": "open_submission_exists",
        "message": (
            f"该 GitHub 仓库已有未关闭的插件申请 #{existing['id']}，"
            "请在原申请中提交更新"
        ),
        "submission_id": existing["id"],
    }


async def test_create_draft_rejects_insecure_github_repository_urls(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "insecure_repo_owner",
        "insecure-repo-owner@example.com",
    )

    invalid_urls = (
        "http://github.com/Project-N-E-K-O/n.e.k.o_plugin_insecure",
        "https://github.com.attacker.invalid/Project-N-E-K-O/n.e.k.o_plugin_insecure",
        "https://user@github.com/Project-N-E-K-O/n.e.k.o_plugin_insecure",
        "https://github.com:443/Project-N-E-K-O/n.e.k.o_plugin_insecure",
        "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_insecure?tab=readme",
        "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_insecure/issues",
    )
    for repo_url in invalid_urls:
        response = await client.post(
            "/api/v1/review/submissions/drafts",
            headers=auth(owner.username),
            json=draft_payload(repo_url=repo_url, slug="insecure"),
        )
        assert response.status_code == 400, repo_url
        assert "GitHub" in response.json()["detail"]


async def test_create_draft_rejects_unknown_submission_fields(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "unknown_field_owner",
        "unknown-field-owner@example.com",
    )
    payload = draft_payload(
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_unknown_field",
        slug="unknown_field",
    )
    payload["categories"] = ["automation"]

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner.username),
        json=payload,
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"
    assert response.json()["detail"][0]["loc"] == ["body", "categories"]


async def test_submit_draft_rejects_unknown_submission_fields(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "unknown_submit_field_owner",
        "unknown-submit-field-owner@example.com",
    )
    draft = await create_draft(
        client,
        owner=owner.username,
        repo_url=(
            "https://github.com/Project-N-E-K-O/"
            "n.e.k.o_plugin_unknown_submit_field"
        ),
        slug="unknown_submit_field",
    )

    response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner.username),
        json={"note": "ready", "categories": ["automation"]},
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"
    assert response.json()["detail"][0]["loc"] == ["body", "categories"]


async def test_repository_identity_is_case_insensitive_across_draft_and_deduplication(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "canonical_repo_owner",
        "canonical-repo-owner@example.com",
    )
    created = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner.username),
        json=draft_payload(
            repo_url=(
                "HTTPS://GITHUB.COM/Project-N-E-K-O/"
                "N.E.K.O_PLUGIN_Canonical_Case.GIT/"
            ),
            slug="canonical_case",
        ),
    )

    assert created.status_code == 201
    assert created.json()["current_snapshot"]["repo_owner"] == "Project-N-E-K-O"
    assert created.json()["current_snapshot"]["repo_name"] == (
        "N.E.K.O_PLUGIN_Canonical_Case"
    )
    submitted = await client.post(
        f"/api/v1/review/submissions/{created.json()['id']}/submit",
        headers=auth(owner.username),
        json={"note": "Submit the same canonical repository identity."},
    )
    assert submitted.status_code == 200

    duplicate = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner.username),
        json=draft_payload(
            repo_url=(
                "https://github.com/project-n-e-k-o/"
                "n.e.k.o_plugin_canonical_case"
            ),
            slug="canonical_case",
        ),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["submission_id"] == created.json()["id"]


async def test_draft_update_cannot_take_another_open_submission_repository(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "draft_repo_change_owner",
        "draft-repo-change@example.com",
    )
    existing = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_existing_repo",
        slug="existing_repo",
    )
    changed = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_changed_repo",
        slug="changed_repo",
    )

    response = await client.put(
        f"/api/v1/review/submissions/{changed['id']}/draft",
        headers=auth(owner.username),
        json={
            "repo_url": (
                "https://github.com/project-n-e-k-o/"
                "N.E.K.O_PLUGIN_EXISTING_REPO.GIT"
            ),
            "plugin_slug": "existing_repo",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "open_submission_exists",
        "message": (
            f"该 GitHub 仓库已有未关闭的插件申请 #{existing['id']}，"
            "请在原申请中提交更新"
        ),
        "submission_id": existing["id"],
    }


async def test_revision_cannot_take_another_open_submission_repository(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "revision_repo_change_owner",
        "revision-repo-change@example.com",
    )
    existing = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_revision_existing",
        slug="revision_existing",
    )
    changed = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_revision_changed",
        slug="revision_changed",
    )
    await submit_draft(
        client,
        owner=owner.username,
        submission_id=changed["id"],
    )

    response = await client.post(
        f"/api/v1/review/submissions/{changed['id']}/revision",
        headers=auth(owner.username),
        json={
            "base_snapshot_id": changed["current_snapshot_id"],
            "note": "Move to the repository that already has an open submission.",
            "repo_url": (
                "HTTPS://GITHUB.COM/project-n-e-k-o/"
                "N.E.K.O_PLUGIN_REVISION_EXISTING.GIT"
            ),
            "plugin_slug": "revision_existing",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "open_submission_exists",
        "message": (
            f"该 GitHub 仓库已有未关闭的插件申请 #{existing['id']}，"
            "请在原申请中提交更新"
        ),
        "submission_id": existing["id"],
    }


async def test_author_can_read_only_their_own_current_snapshot_checks_and_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(db_session, "flow_owner", "flow-owner@example.com")
    other = await create_test_user(db_session, "flow_other", "flow-other@example.com")
    draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_flow_owner",
        slug="flow_owner",
    )
    submitted = await submit_draft(
        client,
        owner=owner.username,
        submission_id=draft["id"],
    )
    snapshot_id = submitted["current_snapshot_id"]
    await record_deterministic_review_evidence(
        db_session,
        snapshot_id,
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="author-visible-failure",
        findings=(
            ReviewEvidenceFindingInput(
                tool="ruff",
                rule_id="F401",
                severity=ReviewCommentSeverity.MINOR,
                target_path="plugin.py",
                start_line=4,
                end_line=4,
                message="Imported name is unused",
                fingerprint="private-runner-fingerprint",
            ),
        ),
    )

    matrix_url = (
        f"/api/v1/review/submissions/{submitted['id']}"
        f"/snapshots/{snapshot_id}/check-matrix"
    )
    evidence_url = (
        f"/api/v1/review/submissions/{submitted['id']}"
        f"/snapshots/{snapshot_id}/evidence"
    )
    matrix = await client.get(matrix_url, headers=auth(owner.username))
    evidence = await client.get(evidence_url, headers=auth(owner.username))
    forbidden_matrix = await client.get(matrix_url, headers=auth(other.username))
    forbidden_evidence = await client.get(evidence_url, headers=auth(other.username))

    assert matrix.status_code == 200
    assert matrix.json()["checks"][0]["conclusion"] == "failed"
    assert matrix.json()["checks"][0]["attempt_count"] == 0
    assert matrix.json()["checks"][0]["max_attempts"] == 10
    assert matrix.json()["checks"][0]["next_retry_at"] is None
    assert "failure_message" not in matrix.json()["checks"][0]
    assert "job_id" not in matrix.json()["checks"][0]
    assert evidence.status_code == 200
    assert evidence.json()["runs"][0]["status"] == "failed"
    assert "external_run_id" not in evidence.json()["runs"][0]
    assert "report_digest" not in evidence.json()["runs"][0]
    assert "fingerprint" not in evidence.json()["runs"][0]["findings"][0]
    assert forbidden_matrix.status_code == 403
    assert forbidden_evidence.status_code == 403


async def test_author_check_matrix_exposes_safe_github_action_diagnostics(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "diagnostic_owner",
        "diagnostic-owner@example.com",
    )
    draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_diagnostic",
        slug="diagnostic",
    )
    submitted = await submit_draft(
        client,
        owner=owner.username,
        submission_id=draft["id"],
    )
    snapshot_id = submitted["current_snapshot_id"]
    db_session.add(
        ReviewJob(
            snapshot_id=snapshot_id,
            requested_by=owner.id,
            status=ReviewJobStatus.FAILED,
            attempt_count=1,
            diagnostic_code="workflow_missing",
            details_url="https://github.com/Project-N-E-K-O/demo/actions/runs/7",
            failure_message=(
                "RunnerError: 仓库缺少标准 .github/workflows/verify.yml"
            ),
            completed_at=datetime(2026, 8, 2, 15, 30),
        )
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}"
        f"/snapshots/{snapshot_id}/check-matrix",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    assert response.json()["commit_sha"] == "a" * 40
    check = response.json()["checks"][0]
    assert check["diagnostic_code"] == "workflow_missing"
    assert check["diagnostic_message"] == "仓库缺少标准 .github/workflows/verify.yml"
    assert check["details_url"].endswith("/actions/runs/7")
    assert check["last_checked_at"] == "2026-08-02T15:30:00Z"
    assert "failure_message" not in check


async def test_submission_progress_identifies_author_system_and_reviewer_actions(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "progress_owner",
        "progress-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "progress_reviewer",
        "progress-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_progress",
        slug="progress",
    )
    submitted = await submit_draft(
        client,
        owner=owner.username,
        submission_id=draft["id"],
    )
    snapshot_id = submitted["current_snapshot_id"]

    await record_deterministic_review_evidence(
        db_session,
        snapshot_id,
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="progress-failed",
    )
    mine = await client.get(
        "/api/v1/review/submissions/mine",
        headers=auth(owner.username),
    )
    admin = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer.username),
    )

    expected_progress = {
        "phase": "author_action",
        "next_actor": "author",
        "title": "自动检查未通过",
        "description": "当前快照发现需要修复的代码问题，请修复后提交新 commit。",
        "diagnostic_code": None,
        "automated_check": {
            "execution_state": "idle",
            "conclusion": "failed",
            "finding_count": 0,
        },
    }
    assert mine.json()["items"][0]["review_progress"] == expected_progress
    assert admin.json()["items"][0]["review_progress"] == expected_progress
    assert admin.json()["items"][0]["author_name"] == owner.username


async def test_submission_progress_describes_a_verification_contract_failure(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "contract_progress_owner",
        "contract-progress@example.com",
    )
    draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_contract_progress",
        slug="contract_progress",
    )
    submitted = await submit_draft(
        client,
        owner=owner.username,
        submission_id=draft["id"],
    )
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="31363569747:1",
        diagnostic_code="workflow_not_standard",
    )

    mine = await client.get(
        "/api/v1/review/submissions/mine",
        headers=auth(owner.username),
    )

    progress = mine.json()["items"][0]["review_progress"]
    assert progress["phase"] == "system_attention"
    assert progress["next_actor"] == "reviewer"
    assert progress["title"] == "自动检查配置需要更新"
    assert progress["diagnostic_code"] == "workflow_not_standard"
    assert progress["description"] == (
        "当前自动检查方式不能用于插件审核，需要管理员或审核员处理。"
    )
    assert "修复代码" not in progress["description"]

    reviewer = await create_test_user(
        db_session,
        "contract_progress_reviewer",
        "contract-progress-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    reviewer_queue = await client.get(
        "/api/v1/admin/review/submissions?scope=open&responsibility=reviewer",
        headers=auth(reviewer.username),
    )
    author_queue = await client.get(
        "/api/v1/admin/review/submissions?scope=open&responsibility=author",
        headers=auth(reviewer.username),
    )
    assert reviewer_queue.status_code == 200
    assert author_queue.status_code == 200
    assert submitted["id"] in {
        item["id"] for item in reviewer_queue.json()["items"]
    }
    assert submitted["id"] not in {
        item["id"] for item in author_queue.json()["items"]
    }


async def test_submission_progress_assigns_repository_access_to_the_author(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "repository_access_owner",
        "repository-access-owner@example.com",
    )
    draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_repository_access",
        slug="repository_access",
    )
    submitted = await submit_draft(
        client,
        owner=owner.username,
        submission_id=draft["id"],
    )
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.ERROR,
        external_run_id="repository-access-error",
        diagnostic_code="github_request_rejected",
    )

    mine = await client.get(
        "/api/v1/review/submissions/mine",
        headers=auth(owner.username),
    )
    progress = mine.json()["items"][0]["review_progress"]
    assert progress["phase"] == "author_action"
    assert progress["next_actor"] == "author"
    assert progress["diagnostic_code"] == "github_request_rejected"


async def test_submission_progress_separates_platform_failure_and_human_review(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "phase_owner",
        "phase-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "phase_reviewer",
        "phase-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")

    failed_draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_phase_failed",
        slug="phase_failed",
    )
    failed = await submit_draft(
        client,
        owner=owner.username,
        submission_id=failed_draft["id"],
    )
    db_session.add(
        ReviewJob(
            snapshot_id=failed["current_snapshot_id"],
            requested_by=owner.id,
            status=ReviewJobStatus.FAILED,
            failure_message="trusted runner command exceeded its resource boundary",
        )
    )
    await db_session.commit()

    passed_draft = await create_draft(
        client,
        owner=owner.username,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_phase_passed",
        slug="phase_passed",
    )
    passed = await submit_draft(
        client,
        owner=owner.username,
        submission_id=passed_draft["id"],
    )
    await record_deterministic_review_evidence(
        db_session,
        passed["current_snapshot_id"],
        status=ReviewEvidenceStatus.PASSED,
        external_run_id="phase-passed",
    )

    started = await client.post(
        f"/api/v1/admin/review/submissions/{passed['id']}/start",
        headers=auth(reviewer.username),
        json={"note": "taking ownership"},
    )
    assert started.status_code == 200
    assert started.json()["review_progress"]["phase"] == "human_review"

    mine = await client.get(
        "/api/v1/review/submissions/mine",
        headers=auth(owner.username),
    )
    progress_by_id = {
        item["id"]: item["review_progress"]
        for item in mine.json()["items"]
    }

    assert progress_by_id[failed["id"]]["phase"] == "system_attention"
    assert progress_by_id[failed["id"]]["next_actor"] == "reviewer"
    assert "failure_message" not in progress_by_id[failed["id"]]["automated_check"]
    assert progress_by_id[passed["id"]]["phase"] == "human_review"
    assert progress_by_id[passed["id"]]["next_actor"] == "reviewer"

    withdrawn = await client.post(
        f"/api/v1/review/submissions/{failed['id']}/withdraw",
        headers=auth(owner.username),
        json={"note": "stopping this submission"},
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["review_progress"]["phase"] == "closed"
    assert withdrawn.json()["review_progress"]["next_actor"] == "none"
