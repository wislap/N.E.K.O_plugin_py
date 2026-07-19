from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Plugin, PluginStatus
from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceStatus
from app.services.review_evidence_service import ReviewEvidenceFindingInput
from app.services.review_job_service import ReviewJobService
from tests.conftest import create_test_user, grant_permission
from tests.review_test_helpers import record_deterministic_review_evidence


pytestmark = pytest.mark.asyncio


async def login(client: AsyncClient, username: str, password: str = "Str0ngPass!42") -> str:
    return f"test-ory-token:{username}"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def create_submitted_review(
    client: AsyncClient,
    owner_token: str,
    *,
    slug: str = "workspace-demo",
) -> dict:
    repo_slug = slug.replace("-", "_")
    draft_response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner_token),
        json={
            "repo_url": f"https://github.com/wislap/n.e.k.o_plugin_{repo_slug}",
            "plugin_name": "Workspace Demo",
            "plugin_slug": repo_slug,
            "description": "A plugin submitted through the new review workspace.",
            "short_description": "Workspace review",
            "zone_slug": "tools",
            "tags": ["工具", "审核"],
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
            "commit_url": f"https://github.com/wislap/n.e.k.o_plugin_{repo_slug}/commit/{'a' * 40}",
            "license_name": "MIT",
            "metadata": {"plugin_toml_path": "plugin.toml"},
        },
    )
    assert draft_response.status_code == 201
    draft = draft_response.json()
    assert draft["status"] == "draft"
    assert draft["current_snapshot"]["metadata"]["plugin_toml_path"] == "plugin.toml"

    submit_response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner_token),
        json={"note": "ready"},
    )
    assert submit_response.status_code == 200
    submitted = submit_response.json()
    assert submitted["status"] == "submitted"
    return submitted


async def record_deterministic_result(
    db_session: AsyncSession,
    submission: dict,
    *,
    status: ReviewEvidenceStatus = ReviewEvidenceStatus.PASSED,
    external_run_id: str | None = None,
    findings: tuple[ReviewEvidenceFindingInput, ...] = (),
) -> None:
    await record_deterministic_review_evidence(
        db_session,
        submission["current_snapshot_id"],
        status=status,
        external_run_id=external_run_id,
        findings=findings,
    )


async def test_review_workspace_contract_blocks_critical_then_approves(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "workspace_owner", "workspace-owner@example.com")
    reviewer = await create_test_user(db_session, "workspace_reviewer", "workspace-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")

    owner_token = await login(client, "workspace_owner")
    reviewer_token = await login(client, "workspace_reviewer")
    submitted = await create_submitted_review(client, owner_token)
    await record_deterministic_result(db_session, submitted)

    overview_response = await client.get(
        "/api/v1/admin/review/overview",
        headers=auth(reviewer_token),
    )
    assert overview_response.status_code == 200
    assert overview_response.json()["submitted"] == 1

    start_response = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "checking GitHub materials"},
    )
    assert start_response.status_code == 200
    in_review = start_response.json()
    assert in_review["status"] == "in_review"
    case_id = in_review["current_review_case_id"]

    comment_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "critical",
            "target_area": "security",
            "target_ref": "plugin.toml",
            "body": "网络权限说明缺失，不能直接通过。",
        },
    )
    assert comment_response.status_code == 201
    comment = comment_response.json()
    assert comment["is_resolved"] is False

    filtered_response = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={"q": "workspace", "severity": "critical", "unresolved_only": True},
    )
    assert filtered_response.status_code == 200
    assert filtered_response.json()["total"] == 1

    blocked_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(reviewer_token),
        json={"summary": "try approve"},
    )
    assert blocked_response.status_code == 400
    assert "Critical" in blocked_response.json()["detail"]

    resolve_response = await client.post(
        f"/api/v1/admin/review/comments/{comment['id']}/resolve",
        headers=auth(reviewer_token),
    )
    assert resolve_response.status_code == 200
    assert resolve_response.json()["is_resolved"] is True

    approve_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(reviewer_token),
        json={"summary": "材料完整，允许上架。"},
    )
    assert approve_response.status_code == 200
    approved = approve_response.json()
    assert approved["status"] == "closed"
    assert approved["decision"] == "approved"
    assert approved["plugin_id"] is not None

    plugin = await db_session.scalar(select(Plugin).where(Plugin.id == approved["plugin_id"]))
    assert plugin is not None
    assert plugin.status == PluginStatus.APPROVED
    assert plugin.slug == "workspace_demo"

    detail_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}",
        headers=auth(reviewer_token),
    )
    assert detail_response.status_code == 200
    event_types = [event["event_type"] for event in detail_response.json()["events"]]
    assert event_types == [
        "draft_created",
        "submitted",
        "review_started",
        "commented",
        "comment_resolved",
        "approved",
    ]


async def test_failed_deterministic_check_blocks_approval_even_when_force_is_requested(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "gate_owner", "gate-owner@example.com")
    reviewer = await create_test_user(db_session, "gate_reviewer", "gate-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")

    submitted = await create_submitted_review(
        client,
        await login(client, "gate_owner"),
        slug="gate-failed-ruff",
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(await login(client, "gate_reviewer")),
        json={},
    )
    assert started.status_code == 200
    case_id = started.json()["current_review_case_id"]

    await record_deterministic_result(
        db_session,
        submitted,
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="gate-failed-ruff-1",
        findings=(
            ReviewEvidenceFindingInput(
                tool="ruff",
                rule_id="F401",
                severity=ReviewCommentSeverity.MINOR,
                target_path="plugin.py",
                start_line=1,
                message="Imported name is unused",
            ),
        ),
    )

    gate_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(await login(client, "gate_reviewer")),
    )
    assert gate_response.status_code == 200
    gate = gate_response.json()
    assert gate == {
        "status": "blocked",
        "can_approve": False,
        "override_allowed": False,
        "automated_check": {
            "state": "failed",
            "finding_count": 1,
            "evidence_run_id": gate["automated_check"]["evidence_run_id"],
        },
        "human_review": {
            "critical": 0,
            "major": 0,
            "minor": 0,
            "nitpick": 0,
            "unresolved": 0,
        },
        "blockers": [
            {
                "code": "deterministic_check_failed",
                "message": "确定性代码检查未通过（1 项）",
                "count": 1,
                "overrideable": False,
            }
        ],
        "warnings": [],
    }

    approve_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(await login(client, "gate_reviewer")),
        json={"summary": "force must not bypass Ruff", "force": True},
    )
    assert approve_response.status_code == 400
    assert "确定性代码检查未通过" in approve_response.json()["detail"]


async def test_approval_gate_waits_for_the_current_snapshot_and_becomes_ready_after_pass(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "ready_owner", "ready-owner@example.com")
    reviewer = await create_test_user(db_session, "ready_reviewer", "ready-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, "ready_owner")
    reviewer_token = await login(client, "ready_reviewer")
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="gate-ready-after-pass",
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={},
    )
    assert started.status_code == 200

    waiting_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(reviewer_token),
    )
    assert waiting_response.status_code == 200
    waiting = waiting_response.json()
    assert waiting["status"] == "waiting"
    assert waiting["can_approve"] is False
    assert waiting["automated_check"]["state"] == "not_started"
    assert [blocker["code"] for blocker in waiting["blockers"]] == [
        "deterministic_check_missing"
    ]

    await record_deterministic_result(db_session, submitted)
    ready_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(reviewer_token),
    )
    assert ready_response.status_code == 200
    ready = ready_response.json()
    assert ready["status"] == "ready"
    assert ready["can_approve"] is True
    assert ready["automated_check"]["state"] == "passed"
    assert ready["blockers"] == []


async def test_approval_gate_distinguishes_a_pending_check_from_runner_failure(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "error_owner", "error-owner@example.com")
    reviewer = await create_test_user(db_session, "error_reviewer", "error-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, "error_owner")
    reviewer_token = await login(client, "error_reviewer")
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="gate-runner-error",
    )

    enqueued = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/snapshots/{submitted['current_snapshot_id']}/jobs",
        headers=auth(reviewer_token),
    )
    assert enqueued.status_code == 202

    pending_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(reviewer_token),
    )
    assert pending_response.status_code == 200
    assert pending_response.json()["status"] == "waiting"
    assert pending_response.json()["automated_check"]["state"] == "queued"

    now = datetime(2026, 7, 19, 12, 30, tzinfo=UTC)
    job_service = ReviewJobService()
    claimed = await job_service.claim_next(
        db_session,
        worker_id="gate-test-worker",
        now=now,
        lease_duration=timedelta(minutes=15),
    )
    assert claimed is not None
    await job_service.fail(
        db_session,
        job_id=claimed.id,
        lease_token=claimed.lease_token,
        message="Docker daemon unavailable",
        now=now + timedelta(seconds=1),
    )

    error_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(reviewer_token),
    )
    assert error_response.status_code == 200
    gate = error_response.json()
    assert gate["status"] == "attention"
    assert gate["automated_check"]["state"] == "error"
    assert gate["blockers"][0]["code"] == "deterministic_check_error"


async def test_review_workspace_major_requires_force_and_reopen_keeps_history(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "workspace_owner2", "workspace-owner2@example.com")
    reviewer = await create_test_user(db_session, "workspace_reviewer2", "workspace-reviewer2@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, "workspace_owner2")
    reviewer_token = await login(client, "workspace_reviewer2")
    submitted = await create_submitted_review(client, owner_token, slug="workspace-major")
    await record_deterministic_result(db_session, submitted)

    start_response = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={},
    )
    assert start_response.status_code == 200
    case_id = start_response.json()["current_review_case_id"]

    major_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "major",
            "target_area": "metadata",
            "target_ref": "README.md",
            "body": "说明偏短，但不阻塞本次测试上架。",
        },
    )
    assert major_response.status_code == 201

    blocked_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(reviewer_token),
        json={"summary": "approve without force"},
    )
    assert blocked_response.status_code == 400
    assert "Major" in blocked_response.json()["detail"]

    missing_override_reason = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(reviewer_token),
        json={"force": True},
    )
    assert missing_override_reason.status_code == 400
    assert "必须填写审核结论摘要" in missing_override_reason.json()["detail"]

    approve_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(reviewer_token),
        json={"summary": "accept remaining major", "force": True},
    )
    assert approve_response.status_code == 200
    assert approve_response.json()["decision"] == "approved"

    reopen_response = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/reopen",
        headers=auth(reviewer_token),
        json={"note": "mistaken approve, reopen for audit"},
    )
    assert reopen_response.status_code == 200
    reopened = reopen_response.json()
    assert reopened["status"] == "in_review"
    assert reopened["decision"] is None
    assert reopened["current_review_case_id"] != case_id

    owner_detail = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}",
        headers=auth(owner_token),
    )
    assert owner_detail.status_code == 200
    assert len(owner_detail.json()["review_cases"]) == 2


async def test_owner_revision_supersedes_open_review_case(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "revision_owner", "revision-owner@example.com")
    reviewer = await create_test_user(db_session, "revision_reviewer", "revision-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")

    owner_token = await login(client, "revision_owner")
    reviewer_token = await login(client, "revision_reviewer")
    submitted = await create_submitted_review(client, owner_token, slug="revision-demo")

    start_response = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "first pass"},
    )
    assert start_response.status_code == 200
    first_case_id = start_response.json()["current_review_case_id"]

    comment_response = await client.post(
        f"/api/v1/admin/review/cases/{first_case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "major",
            "target_area": "docs",
            "body": "README 需要补充使用方式。",
        },
    )
    assert comment_response.status_code == 201

    revision_response = await client.post(
        f"/api/v1/review/submissions/{submitted['id']}/revision",
        headers=auth(owner_token),
        json={
            "description": "A plugin submitted through the new review workspace. README updated.",
            "submitted_ref": "fix-readme",
            "resolved_commit": "b" * 40,
            "note": "已补充 README 使用方式。",
        },
    )
    assert revision_response.status_code == 200
    revised = revision_response.json()
    assert revised["status"] == "submitted"
    assert revised["current_review_case_id"] is None
    assert revised["current_snapshot"]["revision_number"] == 2
    assert revised["current_snapshot"]["submitted_ref"] == "fix-readme"
    assert len(revised["snapshots"]) == 2

    first_case = next(case for case in revised["review_cases"] if case["id"] == first_case_id)
    assert first_case["status"] == "closed"
    assert first_case["decision"] == "superseded"

    restart_response = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "second pass"},
    )
    assert restart_response.status_code == 200
    assert restart_response.json()["status"] == "in_review"
    assert restart_response.json()["current_review_case_id"] != first_case_id


async def test_review_workspace_permissions(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "workspace_owner3", "workspace-owner3@example.com")
    await create_test_user(db_session, "workspace_plain", "workspace-plain@example.com")
    owner_token = await login(client, "workspace_owner3")
    plain_token = await login(client, "workspace_plain")
    submitted = await create_submitted_review(client, owner_token, slug="workspace-perms")

    admin_list_response = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(plain_token),
    )
    assert admin_list_response.status_code == 403

    other_detail_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}",
        headers=auth(plain_token),
    )
    assert other_detail_response.status_code == 403
