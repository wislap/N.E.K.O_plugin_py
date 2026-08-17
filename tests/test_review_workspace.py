from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Plugin, PluginStatus
from app.models.notification import Notification
from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceStatus
from app.models.review_job import ReviewJob, ReviewJobStatus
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


async def test_review_comment_target_ref_rejects_active_content_schemes(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "target_ref_owner",
        "target-ref-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "target_ref_reviewer",
        "target-ref-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, owner.username)
    reviewer_token = await login(client, reviewer.username)
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="target-ref",
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "Validate review targets."},
    )
    assert started.status_code == 200
    case_id = started.json()["current_review_case_id"]

    for target_ref in (
        "javascript:alert(1)",
        "javascript:1",
        "data:text/html,<script>alert(1)</script>",
        "data:1",
        "vbscript:msgbox(1)",
        "//attacker.invalid/payload",
        "https://attacker.invalid/payload",
        "../outside-repository",
    ):
        response = await client.post(
            f"/api/v1/admin/review/cases/{case_id}/comments",
            headers=auth(reviewer_token),
            json={
                "severity": "minor",
                "target_area": "code",
                "target_ref": target_ref,
                "body": "Unsafe target reference must be rejected.",
            },
        )
        assert response.status_code == 422, target_ref

    safe_comment = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "minor",
            "target_area": "code",
            "target_ref": "src/plugin.py:12",
            "body": "Safe repository-relative target.",
        },
    )
    assert safe_comment.status_code == 201

    safe_github_comment = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "minor",
            "target_area": "code",
            "target_ref": (
                "https://github.com/wislap/"
                "n.e.k.o_plugin_target_ref/blob/main/src/plugin.py"
            ),
            "body": "Safe GitHub target.",
        },
    )
    assert safe_github_comment.status_code == 201

    unsafe_update = await client.patch(
        f"/api/v1/admin/review/comments/{safe_comment.json()['id']}",
        headers=auth(reviewer_token),
        json={"target_ref": "file:///etc/passwd"},
    )
    assert unsafe_update.status_code == 422


async def test_review_handoffs_notify_only_the_concrete_responsible_user(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(db_session, "handoff_owner", "handoff-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "handoff_reviewer",
        "handoff-reviewer@example.com",
    )
    observer = await create_test_user(
        db_session,
        "handoff_observer",
        "handoff-observer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    await grant_permission(db_session, observer, "plugin:review")
    owner_token = await login(client, "handoff_owner")
    reviewer_token = await login(client, "handoff_reviewer")
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="handoff-demo",
    )

    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "开始审核"},
    )
    assert started.status_code == 200
    case_id = started.json()["current_review_case_id"]

    comment_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "major",
            "target_area": "code",
            "body": "请修复阻塞问题。",
        },
    )
    assert comment_response.status_code == 201
    comment_id = comment_response.json()["id"]
    assert (
        await client.post(
            f"/api/v1/admin/review/comments/{comment_id}/resolve",
            headers=auth(reviewer_token),
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/v1/admin/review/comments/{comment_id}/reopen",
            headers=auth(reviewer_token),
        )
    ).status_code == 200

    revision = await client.post(
        f"/api/v1/review/submissions/{submitted['id']}/revision",
        headers=auth(owner_token),
        json={
            "base_snapshot_id": submitted["current_snapshot_id"],
            "description": f"{submitted['current_snapshot']['description']} 已修订。",
            "note": "已按意见修订",
        },
    )
    assert revision.status_code == 200
    restarted = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "复审新版本"},
    )
    assert restarted.status_code == 200
    new_case_id = restarted.json()["current_review_case_id"]
    rejected = await client.post(
        f"/api/v1/admin/review/cases/{new_case_id}/reject",
        headers=auth(reviewer_token),
        json={"summary": "仍不符合要求"},
    )
    assert rejected.status_code == 200

    owner_notifications = list(
        (
            await db_session.execute(
                select(Notification)
                .where(Notification.user_id == owner.id)
                .order_by(Notification.id)
            )
        ).scalars()
    )
    assert [item.title for item in owner_notifications] == [
        "插件申请已开始审核",
        "插件投稿有新的审核意见",
        "一条审核意见被重新打开",
        "插件申请已开始审核",
        "插件申请未通过",
    ]
    reviewer_notifications = list(
        (
            await db_session.execute(
                select(Notification).where(Notification.user_id == reviewer.id)
            )
        ).scalars()
    )
    assert reviewer_notifications == []
    assert all(item.type == "review_handoff" for item in owner_notifications)
    observer_notification_count = await db_session.scalar(
        select(func.count(Notification.id)).where(Notification.user_id == observer.id)
    )
    assert observer_notification_count == 0


async def test_low_severity_findings_still_notify_the_author(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """A minor or nitpick finding must reach the author.

    ``_review_progress`` hands responsibility back to the author for any
    unresolved finding regardless of severity, so re-introducing a
    ``severity in {CRITICAL, MAJOR}`` filter on the notification path would once
    again leave the author uninformed while the system claims it is their turn.
    """
    owner = await create_test_user(
        db_session,
        "low_severity_owner",
        "low-severity-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "low_severity_reviewer",
        "low-severity-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, owner.username)
    reviewer_token = await login(client, reviewer.username)
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="low-severity",
    )

    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "开始审核"},
    )
    assert started.status_code == 200
    case_id = started.json()["current_review_case_id"]

    comment_ids: dict[str, int] = {}
    for severity in ("minor", "nitpick"):
        created = await client.post(
            f"/api/v1/admin/review/cases/{case_id}/comments",
            headers=auth(reviewer_token),
            json={
                "severity": severity,
                "target_area": "code",
                "body": f"{severity} 级别的审核意见也要通知作者。",
            },
        )
        assert created.status_code == 201, severity
        payload = created.json()
        assert payload["severity"] == severity
        comment_ids[severity] = payload["id"]

    added_notifications = list(
        (
            await db_session.execute(
                select(Notification)
                .where(
                    Notification.user_id == owner.id,
                    Notification.title_key
                    == "notifications.review_comment_added.title",
                )
                .order_by(Notification.id)
            )
        ).scalars()
    )
    # One notification per low-severity finding, addressed to the author.
    assert len(added_notifications) == 2
    assert {item.user_id for item in added_notifications} == {owner.id}
    assert [item.content_key for item in added_notifications] == [
        "notifications.review_comment_added.content",
        "notifications.review_comment_added.content",
    ]
    assert [item.title for item in added_notifications] == [
        "插件投稿有新的审核意见",
        "插件投稿有新的审核意见",
    ]
    assert [item.type for item in added_notifications] == [
        "review_handoff",
        "review_handoff",
    ]
    # Each severity produced its own notification, not one collapsed row.
    assert {item.dedupe_key for item in added_notifications} == {
        f"review:{submitted['id']}:comment:{comment_ids['minor']}:added",
        f"review:{submitted['id']}:comment:{comment_ids['nitpick']}:added",
    }

    reviewer_notification_count = await db_session.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == reviewer.id
        )
    )
    assert reviewer_notification_count == 0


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
    checks = gate.pop("checks")
    assert len(checks) == 1
    assert checks[0]["check_id"] == "plugin.verify"
    assert checks[0]["execution_state"] == "idle"
    assert checks[0]["conclusion"] == "failed"
    assert checks[0]["finding_count"] == 1
    assert checks[0]["required"] is True
    assert checks[0]["blocking"] is True
    assert checks[0]["waiver_eligible"] is False
    assert gate == {
        "status": "blocked",
        "can_approve": False,
        "override_allowed": False,
        "automated_check": {
            "state": "failed",
            "finding_count": 1,
            "evidence_run_id": gate["automated_check"]["evidence_run_id"],
            "waiver": None,
            "waiver_eligible": False,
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
                "code": "required_check_failed:plugin.verify",
                "message": "Plugin verification 未通过（1 项）",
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
    assert "Plugin verification 未通过" in approve_response.json()["detail"]


@pytest.mark.parametrize(
    "diagnostic_code",
    ["workflow_missing", "workflow_disabled", "workflow_not_run"],
)
async def test_unavailable_standard_workflow_degrades_to_manual_review(
    client: AsyncClient,
    db_session: AsyncSession,
    diagnostic_code: str,
):
    suffix = diagnostic_code.removeprefix("workflow_")
    owner = await create_test_user(
        db_session,
        f"degraded_{suffix}_owner",
        f"degraded-{suffix}-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        f"degraded_{suffix}_reviewer",
        f"degraded-{suffix}-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submitted = await create_submitted_review(
        client,
        await login(client, owner.username),
        slug=f"degraded-{suffix}-workflow",
    )
    db_session.add(
        ReviewJob(
            snapshot_id=submitted["current_snapshot_id"],
            requested_by=owner.id,
            status=ReviewJobStatus.FAILED,
            diagnostic_code=diagnostic_code,
            failure_message=f"RunnerError: {diagnostic_code}",
            completed_at=datetime(2026, 8, 3, 1, 0, tzinfo=UTC),
        )
    )
    await db_session.commit()

    gate_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(await login(client, reviewer.username)),
    )
    assert gate_response.status_code == 200
    gate = gate_response.json()
    assert gate["status"] == "ready"
    assert gate["can_approve"] is True
    assert gate["blockers"] == []
    assert [warning["code"] for warning in gate["warnings"]] == [
        "verification_degraded:plugin.verify"
    ]
    assert "降级为人工审核" in gate["warnings"][0]["message"]

    detail = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}",
        headers=auth(await login(client, reviewer.username)),
    )
    assert detail.status_code == 200
    assert detail.json()["review_progress"] == {
        "phase": "degraded_review",
        "next_actor": "reviewer",
        "title": "已降级为人工审核",
        "description": "插件仓库未提供当前 commit 的标准 Verify CI 结果；当前申请可以继续人工审核，但没有 GitHub Actions 验证背书。",
        "diagnostic_code": None,
        "automated_check": {
            "execution_state": "idle",
            "conclusion": "error",
            "finding_count": 0,
        },
    }

    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(await login(client, reviewer.username)),
        json={},
    )
    assert started.status_code == 200
    case_id = started.json()["current_review_case_id"]

    approved = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=auth(await login(client, reviewer.username)),
        json={"summary": "已完成人工审核；该仓库未接入标准 Verify CI。"},
    )
    assert approved.status_code == 200
    assert approved.json()["decision"] == "approved"


async def test_reviewer_cannot_waive_the_required_plugin_verification(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "waiver_owner", "waiver-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "waiver_reviewer",
        "waiver-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, "waiver_owner")
    reviewer_token = await login(client, "waiver_reviewer")
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="gate-waived-ruff",
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={},
    )
    assert started.status_code == 200

    await record_deterministic_result(
        db_session,
        submitted,
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="gate-waived-ruff-1",
        findings=(
            ReviewEvidenceFindingInput(
                tool="ruff",
                rule_id="I001",
                severity=ReviewCommentSeverity.MINOR,
                target_path="plugin.py",
                start_line=1,
                message="Import block is un-sorted or un-formatted",
            ),
        ),
    )
    blocked = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(reviewer_token),
    )
    evidence_run_id = blocked.json()["automated_check"]["evidence_run_id"]
    assert blocked.json()["automated_check"]["waiver_eligible"] is False

    waived = await client.post(
        f"/api/v1/admin/review/evidence/{evidence_run_id}/waiver",
        headers=auth(reviewer_token),
        json={"reason": "Only import ordering findings; accepted for this release."},
    )
    assert waived.status_code == 400


async def test_ruff_waiver_rejects_non_ruff_evidence_and_non_reviewers(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "non_ruff_owner",
        "non-ruff-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "non_ruff_reviewer",
        "non-ruff-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, owner.username)
    reviewer_token = await login(client, reviewer.username)
    submitted = await create_submitted_review(
        client,
        owner_token,
        slug="gate-non-ruff",
    )
    await record_deterministic_result(
        db_session,
        submitted,
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="gate-non-ruff-1",
        findings=(
            ReviewEvidenceFindingInput(
                tool="semgrep",
                rule_id="python.lang.security.audit.exec-detected",
                severity=ReviewCommentSeverity.CRITICAL,
                target_path="plugin.py",
                start_line=1,
                message="Use of exec detected",
            ),
        ),
    )
    gate = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/approval-gate",
        headers=auth(reviewer_token),
    )
    evidence_run_id = gate.json()["automated_check"]["evidence_run_id"]
    assert gate.json()["automated_check"]["waiver_eligible"] is False

    forbidden = await client.post(
        f"/api/v1/admin/review/evidence/{evidence_run_id}/waiver",
        headers=auth(owner_token),
        json={"reason": "The plugin author must not waive review evidence."},
    )
    assert forbidden.status_code == 403

    rejected = await client.post(
        f"/api/v1/admin/review/evidence/{evidence_run_id}/waiver",
        headers=auth(reviewer_token),
        json={"reason": "This is not Ruff and must remain blocking evidence."},
    )
    assert rejected.status_code == 400
    assert "仅能豁免 Ruff" in rejected.json()["detail"]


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
            "required_check_missing:plugin.verify"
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
    assert gate["blockers"][0]["code"] == "required_check_error:plugin.verify"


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
            "base_snapshot_id": submitted["current_snapshot_id"],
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


async def test_admin_review_scopes_keep_closed_submissions_out_of_the_work_queue(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "review_scope_owner",
        "review-scope-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "review_scope_reviewer",
        "review-scope-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, owner.username)
    reviewer_token = await login(client, reviewer.username)
    open_submission = await create_submitted_review(
        client,
        owner_token,
        slug="scope-open",
    )
    closed_submission = await create_submitted_review(
        client,
        owner_token,
        slug="scope-closed",
    )
    withdrawn = await client.post(
        f"/api/v1/review/submissions/{closed_submission['id']}/withdraw",
        headers=auth(owner_token),
        json={"note": "Author withdrew the test submission."},
    )
    assert withdrawn.status_code == 200
    reviewer_closed_submission = await create_submitted_review(
        client,
        owner_token,
        slug="scope-reviewer-closed",
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{reviewer_closed_submission['id']}/start",
        headers=auth(reviewer_token),
        json={},
    )
    assert started.status_code == 200
    reviewer_closed = await client.post(
        f"/api/v1/admin/review/cases/{started.json()['current_review_case_id']}/close",
        headers=auth(reviewer_token),
        json={"summary": "Reviewer closed without a decision."},
    )
    assert reviewer_closed.status_code == 200

    workspace = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={"scope": "open", "page_size": 100},
    )
    archive = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={"scope": "archive", "page_size": 100},
    )

    assert workspace.status_code == 200
    assert [item["id"] for item in workspace.json()["items"]] == [
        open_submission["id"]
    ]
    assert archive.status_code == 200
    archived_by_id = {
        item["id"]: item for item in archive.json()["items"]
    }
    assert set(archived_by_id) == {
        closed_submission["id"],
        reviewer_closed_submission["id"],
    }
    assert archived_by_id[closed_submission["id"]]["terminal_kind"] == (
        "author_withdrawn"
    )
    assert archived_by_id[reviewer_closed_submission["id"]]["terminal_kind"] == (
        "reviewer_closed"
    )

    author_archive = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={
            "scope": "archive",
            "terminal_kind": "author_withdrawn",
            "page_size": 1,
        },
    )
    reviewer_archive = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={
            "scope": "archive",
            "terminal_kind": "reviewer_closed",
            "page_size": 1,
        },
    )
    assert author_archive.status_code == 200
    assert reviewer_archive.status_code == 200
    assert author_archive.json()["total"] == 1
    assert [item["id"] for item in author_archive.json()["items"]] == [
        closed_submission["id"]
    ]
    assert reviewer_archive.json()["total"] == 1
    assert [item["id"] for item in reviewer_archive.json()["items"]] == [
        reviewer_closed_submission["id"]
    ]
    assert author_archive.json()["facets"] == {
        "reviewer": 0,
        "author": 0,
        "system": 0,
        "approved": 0,
        "rejected": 0,
        "author_withdrawn": 1,
        "reviewer_closed": 1,
        "superseded": 0,
        "unknown": 0,
    }


async def test_workspace_responsibility_filter_runs_before_pagination(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "responsibility_owner",
        "responsibility-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "responsibility_reviewer",
        "responsibility-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    owner_token = await login(client, owner.username)
    reviewer_token = await login(client, reviewer.username)
    reviewer_submission = await create_submitted_review(
        client,
        owner_token,
        slug="responsibility-reviewer",
    )
    author_submission = await create_submitted_review(
        client,
        owner_token,
        slug="responsibility-author",
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{author_submission['id']}/start",
        headers=auth(reviewer_token),
        json={},
    )
    assert started.status_code == 200
    comment = await client.post(
        f"/api/v1/admin/review/cases/{started.json()['current_review_case_id']}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "major",
            "target_area": "code",
            "body": "请作者修复后提交新 revision。",
        },
    )
    assert comment.status_code == 201

    reviewer_queue = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={
            "scope": "open",
            "responsibility": "reviewer",
            "page_size": 1,
        },
    )

    assert reviewer_queue.status_code == 200
    payload = reviewer_queue.json()
    assert payload["total"] == 1
    assert [item["id"] for item in payload["items"]] == [
        reviewer_submission["id"]
    ]
    assert payload["facets"] == {
        "reviewer": 1,
        "author": 1,
        "system": 0,
        "approved": 0,
        "rejected": 0,
        "author_withdrawn": 0,
        "reviewer_closed": 0,
        "superseded": 0,
        "unknown": 0,
    }


async def test_review_scope_rejects_incompatible_filters(
    client: AsyncClient,
    db_session: AsyncSession,
):
    reviewer = await create_test_user(
        db_session,
        "scope_filter_reviewer",
        "scope-filter-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    reviewer_token = await login(client, reviewer.username)

    archive_with_responsibility = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={"scope": "archive", "responsibility": "reviewer"},
    )
    open_with_terminal_kind = await client.get(
        "/api/v1/admin/review/submissions",
        headers=auth(reviewer_token),
        params={"scope": "open", "terminal_kind": "approved"},
    )

    assert archive_with_responsibility.status_code == 422
    assert open_with_terminal_kind.status_code == 422


async def test_reviewer_close_notifies_the_author_while_self_withdraw_stays_silent(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """The operator decides whether a closure is worth a notification.

    Both paths end the submission with ``ReviewDecision.CANCELED``; the only
    difference is who acted, so both are exercised here side by side.
    """
    author = await create_test_user(
        db_session,
        "closure_notice_author",
        "closure-notice-author@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "closure_notice_reviewer",
        "closure-notice-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    author_token = await login(client, author.username)
    reviewer_token = await login(client, reviewer.username)

    reviewer_closed = await create_submitted_review(
        client,
        author_token,
        slug="closure-notice-reviewer",
    )
    author_withdrawn = await create_submitted_review(
        client,
        author_token,
        slug="closure-notice-author",
    )
    case_ids: dict[int, int] = {}
    for submission in (reviewer_closed, author_withdrawn):
        started = await client.post(
            f"/api/v1/admin/review/submissions/{submission['id']}/start",
            headers=auth(reviewer_token),
            json={"note": "开始审核"},
        )
        assert started.status_code == 200
        case_ids[submission["id"]] = started.json()["current_review_case_id"]

    # Reviewer path: close_case -> _close_case -> CANCELED -> concluded().
    closed = await client.post(
        f"/api/v1/admin/review/cases/{case_ids[reviewer_closed['id']]}/close",
        headers=auth(reviewer_token),
        json={"summary": "仓库已归档，本次投稿关闭。"},
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert closed.json()["decision"] == "canceled"

    # Author path: withdraw() claims the open case directly and never reaches
    # concluded(), so the author's own closure produces no notification at all.
    withdrawn = await client.post(
        f"/api/v1/review/submissions/{author_withdrawn['id']}/withdraw",
        headers=auth(author_token),
        json={"note": "先撤回，等修好再投。"},
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "closed"
    assert withdrawn.json()["decision"] == "canceled"

    async def author_notifications(submission_id: int) -> list[Notification]:
        return list(
            (
                await db_session.execute(
                    select(Notification)
                    .where(
                        Notification.user_id == author.id,
                        Notification.dedupe_key.like(f"review:{submission_id}:%"),
                    )
                    .order_by(Notification.id)
                )
            ).scalars()
        )

    reviewer_closed_notifications = await author_notifications(reviewer_closed["id"])
    author_withdrawn_notifications = await author_notifications(
        author_withdrawn["id"]
    )

    # Reviewer closure: review_started plus exactly one closure notice.
    assert len(reviewer_closed_notifications) == 2
    closure_notice = reviewer_closed_notifications[-1]
    assert closure_notice.title == "插件投稿已关闭"
    assert closure_notice.title_key == "notifications.review_closed.title"
    assert closure_notice.content_key == "notifications.review_closed.content"
    assert closure_notice.type == "review_handoff"
    assert closure_notice.target_url == (
        f"/my/plugins?submission={reviewer_closed['id']}&section=overview"
    )
    assert closure_notice.dedupe_key == (
        f"review:{reviewer_closed['id']}:closed:canceled"
    )

    # Author withdrawal: only the earlier review_started notice survives.
    assert len(author_withdrawn_notifications) == 1
    assert author_withdrawn_notifications[0].dedupe_key == (
        f"review:{author_withdrawn['id']}:case:"
        f"{case_ids[author_withdrawn['id']]}:started"
    )
    assert [
        item
        for item in author_withdrawn_notifications
        if item.title_key == "notifications.review_closed.title"
    ] == []

    closure_notice_count = await db_session.scalar(
        select(func.count(Notification.id)).where(
            Notification.title_key == "notifications.review_closed.title"
        )
    )
    assert closure_notice_count == 1
    reviewer_notification_count = await db_session.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == reviewer.id
        )
    )
    assert reviewer_notification_count == 0
