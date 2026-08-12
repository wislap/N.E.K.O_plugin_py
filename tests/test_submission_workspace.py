from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginReviewEvent, ReviewEventType
from app.models.review_evidence import ReviewEvidenceStatus
from app.schemas.review_timeline import ReviewTimelineItem
from app.services.submission_workspace_service import submission_workspace_service
from tests.conftest import create_test_user, grant_permission
from tests.review_test_helpers import record_deterministic_review_evidence


pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


def has_explicit_utc_offset(value: str) -> bool:
    return value.endswith(("Z", "+00:00"))


async def create_submitted_review(client: AsyncClient, username: str) -> dict:
    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(username),
        json={
            "repo_url": "https://github.com/wislap/n.e.k.o_plugin_workspace_view",
            "plugin_name": "Workspace View",
            "plugin_slug": "workspace_view",
            "description": "Developer-facing submission workspace.",
            "zone_slug": "tools",
            "tags": ["工具"],
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
            "commit_url": f"https://github.com/wislap/n.e.k.o_plugin_workspace_view/commit/{'a' * 40}",
            "license_name": "MIT",
        },
    )
    assert draft.status_code == 201
    submitted = await client.post(
        f"/api/v1/review/submissions/{draft.json()['id']}/submit",
        headers=auth(username),
        json={"note": "ready"},
    )
    assert submitted.status_code == 200
    return submitted.json()


async def test_author_workspace_consolidates_current_review_state(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_view_owner",
        "workspace-view-owner@example.com",
    )
    outsider = await create_test_user(
        db_session,
        "workspace_view_outsider",
        "workspace-view-outsider@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.PASSED,
        external_run_id="workspace-view-pass",
    )

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    forbidden = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(outsider.username),
    )

    assert response.status_code == 200
    assert forbidden.status_code == 403
    workspace = response.json()
    assert workspace["submission"]["id"] == submitted["id"]
    assert workspace["overview"]["action_required"] is False
    assert workspace["overview"]["action_count"] == 0
    assert workspace["overview"]["automatic_action_count"] == 0
    assert workspace["overview"]["current_feedback_action_count"] == 0
    assert workspace["overview"]["automatic_attention_count"] == 0
    assert workspace["overview"]["unresolved_feedback_count"] == 0
    assert workspace["overview"]["current_revision"] == 1
    assert workspace["overview"]["next_actor"] == "reviewer"
    assert workspace["overview"]["last_meaningful_at"] is not None
    assert workspace["automated_review"]["matrix"]["commit_sha"] == "a" * 40
    assert workspace["automated_review"]["matrix"]["checks"][0]["conclusion"] == "passed"
    assert workspace["automated_review"]["evidence"]["runs"][0]["status"] == "passed"
    assert workspace["feedback"] == []
    assert workspace["revisions"][0]["snapshot"]["revision_number"] == 1
    assert workspace["activity"]["raw_count"] >= 3
    assert workspace["activity"]["groups"]
    revision_event = next(
        group["items"][0]
        for group in workspace["activity"]["groups"]
        if group["kind"] == "draft_created"
    )
    assert revision_event["metadata"]["commit_sha"] == "a" * 40
    assert revision_event["metadata"]["submitted_ref"] == "main"
    assert revision_event["metadata"]["revision_number"] == 1


async def test_author_workspace_exposes_the_evidence_contract_diagnostic(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_contract_owner",
        "workspace-contract@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="31363569747:1",
        diagnostic_code="workflow_not_standard",
    )

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    workspace = response.json()
    check = workspace["automated_review"]["matrix"]["checks"][0]
    assert check["conclusion"] == "failed"
    assert check["diagnostic_code"] == "workflow_not_standard"
    assert check["finding_count"] == 0
    assert workspace["overview"]["automatic_action_count"] == 0


@pytest.mark.parametrize(
    "diagnostic_code",
    [
        "workflow_missing",
        "workflow_disabled",
        "workflow_not_run",
        "workflow_not_standard",
        "workflow_evidence_missing",
        "workflow_evidence_invalid",
        "workflow_evidence_mismatch",
    ],
)
async def test_platform_owned_check_failure_stays_out_of_author_todos(
    client: AsyncClient,
    db_session: AsyncSession,
    diagnostic_code: str,
):
    owner = await create_test_user(
        db_session,
        "workspace_contract_feedback_owner",
        "workspace-contract-feedback@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "workspace_contract_feedback_reviewer",
        "workspace-contract-feedback-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submitted = await create_submitted_review(client, owner.username)
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer.username),
        json={"note": "Review the current revision."},
    )
    assert started.status_code == 200
    comment = await client.post(
        f"/api/v1/admin/review/cases/{started.json()['current_review_case_id']}/comments",
        headers=auth(reviewer.username),
        json={
            "severity": "major",
            "target_area": "docs",
            "body": "Please clarify the installation instructions.",
        },
    )
    assert comment.status_code == 201
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.FAILED,
        external_run_id=f"workspace-contract-feedback-{diagnostic_code}",
        diagnostic_code=diagnostic_code,
    )

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    overview = response.json()["overview"]
    assert overview["next_actor"] == "author"
    assert overview["action_count"] == 1
    assert overview["current_feedback_action_count"] == 1
    assert overview["automatic_action_count"] == 0


async def test_workspace_timestamps_include_an_explicit_utc_offset(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_utc_owner",
        "workspace-utc-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "workspace_utc_reviewer",
        "workspace-utc-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submitted = await create_submitted_review(client, owner.username)
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer.username),
        json={"note": "Review UTC response contract."},
    )
    assert started.status_code == 200
    comment = await client.post(
        f"/api/v1/admin/review/cases/{started.json()['current_review_case_id']}/comments",
        headers=auth(reviewer.username),
        json={
            "severity": "minor",
            "target_area": "docs",
            "body": "Check timestamp serialization.",
        },
    )
    assert comment.status_code == 201
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.PASSED,
        external_run_id="workspace-utc-pass",
    )

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    workspace = response.json()
    assert has_explicit_utc_offset(workspace["overview"]["last_meaningful_at"])
    assert has_explicit_utc_offset(workspace["feedback"][0]["created_at"])
    assert has_explicit_utc_offset(workspace["feedback"][0]["updated_at"])
    check = workspace["automated_review"]["matrix"]["checks"][0]
    assert has_explicit_utc_offset(check["completed_at"])
    evidence_run = workspace["automated_review"]["evidence"]["runs"][0]
    assert has_explicit_utc_offset(evidence_run["completed_at"])
    assert workspace["activity"]["groups"]
    assert all(
        has_explicit_utc_offset(group[field])
        for group in workspace["activity"]["groups"]
        for field in ("started_at", "ended_at")
    )


async def test_workspace_state_matrix_failed_check_then_withdrawn(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_state_owner",
        "workspace-state-owner@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="workspace-state-failed",
    )

    failed_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert failed_response.status_code == 200
    failed = failed_response.json()
    assert failed["submission"]["review_progress"]["phase"] == "author_action"
    assert failed["overview"]["next_actor"] == "author"
    assert failed["overview"]["action_required"] is True
    assert failed["overview"]["automatic_action_count"] == 1

    withdrawn = await client.post(
        f"/api/v1/review/submissions/{submitted['id']}/withdraw",
        headers=auth(owner.username),
        json={"note": "stop this submission"},
    )
    assert withdrawn.status_code == 200
    closed_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert closed_response.status_code == 200
    closed = closed_response.json()
    assert closed["submission"]["review_progress"]["phase"] == "closed"
    assert closed["overview"]["next_actor"] == "none"
    assert closed["overview"]["action_required"] is False
    assert closed["overview"]["action_count"] == 0


async def test_workspace_counts_repository_access_recovery_as_an_author_action(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_repository_access_owner",
        "workspace-repository-access@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    await record_deterministic_review_evidence(
        db_session,
        submitted["current_snapshot_id"],
        status=ReviewEvidenceStatus.ERROR,
        external_run_id="workspace-repository-access-error",
        diagnostic_code="github_request_rejected",
    )

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert response.status_code == 200
    workspace = response.json()
    assert workspace["submission"]["review_progress"]["next_actor"] == "author"
    assert workspace["overview"]["action_required"] is True
    assert workspace["overview"]["action_count"] == 1
    assert workspace["overview"]["automatic_action_count"] == 1


async def test_workspace_collapses_repeated_unchanged_check_results(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_activity_owner",
        "workspace-activity-owner@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    for index in range(3):
        await record_deterministic_review_evidence(
            db_session,
            submitted["current_snapshot_id"],
            status=ReviewEvidenceStatus.PASSED,
            external_run_id=f"workspace-repeat-{index}",
        )

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    activity = response.json()["activity"]
    completed_groups = [
        group for group in activity["groups"] if group["kind"] == "check_completed"
    ]
    assert len(completed_groups) == 1
    assert completed_groups[0]["raw_count"] == 3
    assert len(completed_groups[0]["items"]) == 3
    assert activity["raw_count"] > len(activity["groups"])


async def test_workspace_reports_when_older_activity_is_truncated(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_activity_page_owner",
        "workspace-activity-page-owner@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    db_session.add_all(
        [
            PluginReviewEvent(
                submission_id=submitted["id"],
                actor_id=owner.id,
                event_type=ReviewEventType.DRAFT_UPDATED,
                payload={
                    "snapshot_id": submitted["current_snapshot_id"],
                    "sequence": index,
                },
            )
            for index in range(205)
        ]
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    activity = response.json()["activity"]
    assert activity["raw_count"] == 200
    assert activity["total_raw_count"] > activity["raw_count"]
    assert activity["has_more"] is True
    assert activity["next_cursor"]

    older_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
        params={"activity_cursor": activity["next_cursor"]},
    )
    assert older_response.status_code == 200
    older_activity = older_response.json()["activity"]
    current_ids = {
        item["id"] for group in activity["groups"] for item in group["items"]
    }
    older_ids = {
        item["id"]
        for group in older_activity["groups"]
        for item in group["items"]
    }
    assert older_ids
    assert current_ids.isdisjoint(older_ids)
    assert older_activity["total_raw_count"] == activity["total_raw_count"]


async def test_activity_cursor_does_not_skip_large_same_timestamp_batches(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_activity_tie_owner",
        "workspace-activity-tie-owner@example.com",
    )
    submitted = await create_submitted_review(client, owner.username)
    occurred_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
    events = [
        PluginReviewEvent(
            submission_id=submitted["id"],
            actor_id=owner.id,
            event_type=ReviewEventType.DRAFT_UPDATED,
            payload={"sequence": index},
            created_at=occurred_at,
        )
        for index in range(405)
    ]
    db_session.add_all(events)
    await db_session.commit()
    expected_ids = {f"event:{event.id}" for event in events}

    cursor = None
    loaded_ids: set[str] = set()
    for _ in range(5):
        response = await client.get(
            f"/api/v1/review/submissions/{submitted['id']}/workspace",
            headers=auth(owner.username),
            params={"activity_cursor": cursor} if cursor else None,
        )
        assert response.status_code == 200
        activity = response.json()["activity"]
        page_ids = {
            item["id"]
            for group in activity["groups"]
            for item in group["items"]
        }
        assert loaded_ids.isdisjoint(page_ids)
        loaded_ids.update(page_ids)
        cursor = activity["next_cursor"]
        if not activity["has_more"]:
            break

    assert expected_ids <= loaded_ids


async def test_previous_revision_feedback_is_visible_without_becoming_a_new_author_task(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "workspace_revision_owner",
        "workspace-revision-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "workspace_revision_reviewer",
        "workspace-revision-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submitted = await create_submitted_review(client, owner.username)
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer.username),
        json={"note": "review"},
    )
    assert started.status_code == 200
    comment = await client.post(
        f"/api/v1/admin/review/cases/{started.json()['current_review_case_id']}/comments",
        headers=auth(reviewer.username),
        json={
            "severity": "major",
            "target_area": "docs",
            "target_ref": "README.md",
            "body": "请补充隐私说明。",
        },
    )
    assert comment.status_code == 201
    current_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert current_response.status_code == 200
    current_overview = current_response.json()["overview"]
    assert current_overview["action_required"] is True
    assert current_overview["action_count"] == 1
    assert current_overview["current_feedback_action_count"] == 1
    current_feedback = current_response.json()["feedback"][0]
    assert current_feedback["disposition"] == "current_action"
    assert current_feedback["actionable"] is True
    assert current_feedback["superseded_by_revision"] is None

    resolved_comment = await client.post(
        f"/api/v1/admin/review/comments/{comment.json()['id']}/resolve",
        headers=auth(reviewer.username),
    )
    assert resolved_comment.status_code == 200
    resolved_workspace = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert resolved_workspace.status_code == 200
    assert resolved_workspace.json()["feedback"][0]["disposition"] == "resolved"

    reopened_comment = await client.post(
        f"/api/v1/admin/review/comments/{comment.json()['id']}/reopen",
        headers=auth(reviewer.username),
    )
    assert reopened_comment.status_code == 200

    revision = await client.post(
        f"/api/v1/review/submissions/{submitted['id']}/revision",
        headers=auth(owner.username),
        json={
            "base_snapshot_id": submitted["current_snapshot_id"],
            "resolved_commit": "b" * 40,
            "note": "已补充隐私说明，等待复审。",
        },
    )
    assert revision.status_code == 200

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    workspace = response.json()
    assert workspace["overview"]["action_required"] is False
    assert workspace["overview"]["action_count"] == 0
    assert workspace["overview"]["current_feedback_action_count"] == 0
    assert workspace["overview"]["unresolved_feedback_count"] == 1
    assert workspace["feedback"][0]["revision_number"] == 1
    assert workspace["feedback"][0]["disposition"] == "awaiting_recheck"
    assert workspace["feedback"][0]["actionable"] is False
    assert workspace["feedback"][0]["superseded_by_revision"] == 2
    assert workspace["revisions"][0]["snapshot"]["revision_number"] == 2

    recheck = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer.username),
        json={"note": "复核 Revision 2"},
    )
    assert recheck.status_code == 200
    historical_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert historical_response.status_code == 200
    historical_feedback = historical_response.json()["feedback"][0]
    assert historical_feedback["disposition"] == "historical"
    assert historical_feedback["actionable"] is False
    assert historical_feedback["superseded_by_revision"] is None

    second_comment = await client.post(
        f"/api/v1/admin/review/cases/{recheck.json()['current_review_case_id']}/comments",
        headers=auth(reviewer.username),
        json={
            "severity": "major",
            "target_area": "metadata",
            "target_ref": "plugin.json",
            "body": "请补充第二轮元数据说明。",
        },
    )
    assert second_comment.status_code == 201
    third_revision = await client.post(
        f"/api/v1/review/submissions/{submitted['id']}/revision",
        headers=auth(owner.username),
        json={
            "base_snapshot_id": revision.json()["current_snapshot_id"],
            "description": "第三轮补充元数据说明。",
            "note": "处理第二轮意见。",
        },
    )
    assert third_revision.status_code == 200
    third_workspace_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/workspace",
        headers=auth(owner.username),
    )
    assert third_workspace_response.status_code == 200
    feedback_by_id = {
        item["id"]: item for item in third_workspace_response.json()["feedback"]
    }
    assert feedback_by_id[comment.json()["id"]]["disposition"] == "historical"
    assert (
        feedback_by_id[second_comment.json()["id"]]["disposition"]
        == "awaiting_recheck"
    )


async def test_activity_folding_preserves_result_transitions_and_unique_group_ids():
    def item(
        source_id: int,
        outcome: str,
        *,
        actor_role: str = "system",
        next_actor: str = "reviewer",
    ) -> ReviewTimelineItem:
        return ReviewTimelineItem(
            id=f"evidence:{source_id}",
            kind="check_completed",
            occurred_at=datetime(2026, 8, 4, 0, source_id, tzinfo=timezone.utc),
            actor_role=actor_role,
            next_actor=next_actor,
            submission_id=17,
            snapshot_id=41,
            check_id="plugin.verify",
            source_id=source_id,
            outcome=outcome,
            finding_count=0,
            metadata={},
        )

    groups = submission_workspace_service._activity_groups(
        [
            item(1, "passed"),
            item(2, "passed"),
            item(3, "failed"),
            item(4, "passed"),
            item(5, "passed", actor_role="author", next_actor="system"),
            item(6, "passed", actor_role="author", next_actor="system"),
        ]
    )

    completed = [group for group in reversed(groups) if group.kind.value == "check_completed"]
    assert [group.raw_count for group in completed] == [2, 1, 1, 2]
    assert [group.items[0].outcome for group in completed] == ["passed", "failed", "passed", "passed"]
    assert len({group.id for group in completed}) == len(completed)


async def test_activity_cursor_uses_the_complete_timeline_sort_key():
    occurred_at = datetime(2026, 8, 4, 0, 0, tzinfo=timezone.utc)
    earlier_kind = ReviewTimelineItem(
        id="event:z",
        kind="revision_created",
        occurred_at=occurred_at,
        actor_role="author",
        submission_id=17,
        source_id=1,
    )
    later_kind = ReviewTimelineItem(
        id="event:a",
        kind="submitted",
        occurred_at=occurred_at,
        actor_role="author",
        submission_id=17,
        source_id=2,
    )

    cursor = submission_workspace_service.timeline_service.encode_cursor(later_kind)
    decoded = submission_workspace_service.timeline_service.decode_cursor(cursor)

    assert submission_workspace_service.timeline_service.sort_key(earlier_kind) < decoded
    assert submission_workspace_service.timeline_service.sort_key(later_kind) == decoded
