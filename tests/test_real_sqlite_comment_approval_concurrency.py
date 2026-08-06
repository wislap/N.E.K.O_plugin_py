from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.core import security as security_module
from app.models import (
    Notification,
    Plugin,
    PluginReviewCase,
    PluginReviewComment,
    PluginReviewEvent,
    PluginStatus,
    PluginSubmission,
    ReviewCaseStatus,
    ReviewDecision,
    ReviewEventType,
    SubmissionStatus,
    User,
)
from tests.review_test_helpers import record_deterministic_review_evidence
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    real_sqlite_market,  # noqa: F401
)

pytestmark = pytest.mark.asyncio
AUTHOR_TOKEN = "comment-approval-author-token"
REVIEWER_TOKEN = "comment-approval-reviewer-token"
AUTHOR_AUTH_USER_ID = "auth-comment-approval-author"
REVIEWER_AUTH_USER_ID = "auth-comment-approval-reviewer"
SLUG = "comment_approval_race"


class _ExternalAuthArrivalGate:
    """Prove both public requests reached the allowed external Auth seam."""

    def __init__(self) -> None:
        self.armed = False
        self.arrivals: list[str] = []
        self.released_arrivals: tuple[str, str] | None = None
        self._barrier = asyncio.Barrier(2)

    def arm(self) -> None:
        assert not self.armed
        self.armed = True

    async def observe(self, token: str) -> None:
        if not self.armed or token != REVIEWER_TOKEN:
            return
        self.arrivals.append(token)
        await asyncio.wait_for(self._barrier.wait(), timeout=5)
        self.released_arrivals = tuple(self.arrivals)
        self.armed = False


def _introspection(
    *,
    auth_user_id: str,
    identity_id: str,
    username: str,
) -> dict:
    return {
        "active": True,
        "sub": auth_user_id,
        "scope": "openid email profile",
        "client_id": "neko-plugin-market-web-dev",
        "ext": {
            "sub": auth_user_id,
            "auth_user_id": auth_user_id,
            "identity_id": identity_id,
            "email": f"{username}@example.test",
            "email_verified": True,
            "name": username,
            "preferred_username": username,
        },
    }


async def test_major_comment_crossed_with_approval_has_one_coherent_winner(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
):
    """A blocking comment and approval cannot both acquire the open case."""
    system = real_sqlite_market
    auth_arrival_gate = _ExternalAuthArrivalGate()
    claims = {
        AUTHOR_TOKEN: _introspection(
            auth_user_id=AUTHOR_AUTH_USER_ID,
            identity_id="kratos-comment-approval-author",
            username="comment-approval-author",
        ),
        REVIEWER_TOKEN: _introspection(
            auth_user_id=REVIEWER_AUTH_USER_ID,
            identity_id="kratos-comment-approval-reviewer",
            username="comment-approval-reviewer",
        ),
    }

    async def fake_introspect(token: str) -> dict:
        await auth_arrival_gate.observe(token)
        return claims.get(token, {"active": False})

    async def fake_fetch_access(auth_user_id: str | None) -> set[str]:
        if auth_user_id == REVIEWER_AUTH_USER_ID:
            return {"plugin:review"}
        return set()

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)
    monkeypatch.setattr(
        security_module.auth_authorization_service,
        "_fetch_access",
        fake_fetch_access,
    )

    author_headers = authorization(AUTHOR_TOKEN)
    reviewer_headers = authorization(REVIEWER_TOKEN)
    draft_response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=author_headers,
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{SLUG}",
            "plugin_name": "Comment Approval Race",
            "plugin_slug": SLUG,
            "description": "A blocking comment must serialize with approval.",
            "submitted_ref": "main",
            "resolved_commit": "d" * 40,
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    submission_id = draft_response.json()["id"]
    submitted_response = await system.client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=author_headers,
        json={"note": "Ready for comment/approval serialization."},
    )
    assert submitted_response.status_code == 200, submitted_response.text
    snapshot_id = submitted_response.json()["current_snapshot_id"]

    # Approval evidence is fixture setup only. Both contending state changes
    # below enter exclusively through their supported public HTTP endpoints.
    async with system.sessions() as database:
        await record_deterministic_review_evidence(database, snapshot_id)

    started_response = await system.client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=reviewer_headers,
        json={"note": "Start the comment/approval concurrency review."},
    )
    assert started_response.status_code == 200, started_response.text
    case_id = started_response.json()["current_review_case_id"]

    approval_gate = await system.client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/approval-gate",
        headers=reviewer_headers,
    )
    assert approval_gate.status_code == 200, approval_gate.text
    assert approval_gate.json()["can_approve"] is True, approval_gate.text

    initial_notifications = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    assert initial_notifications.status_code == 200
    assert [item["title"] for item in initial_notifications.json()] == [
        "插件申请已开始审核"
    ]

    comment_body = "The declared network permission is incomplete and blocks approval."
    start_barrier = asyncio.Barrier(2)

    async def add_blocking_comment():
        await start_barrier.wait()
        return await system.client.post(
            f"/api/v1/admin/review/cases/{case_id}/comments",
            headers=reviewer_headers,
            json={
                "severity": "major",
                "target_area": "security",
                "target_ref": "plugin.toml",
                "body": comment_body,
            },
        )

    async def approve_case():
        await start_barrier.wait()
        return await system.client.post(
            f"/api/v1/admin/review/cases/{case_id}/approve",
            headers=reviewer_headers,
            json={"summary": "Approve only if no blocking comment wins."},
        )

    auth_arrival_gate.arm()
    comment_response, approve_response = await asyncio.gather(
        add_blocking_comment(),
        approve_case(),
    )
    assert auth_arrival_gate.arrivals == [REVIEWER_TOKEN, REVIEWER_TOKEN]
    assert auth_arrival_gate.released_arrivals == (
        REVIEWER_TOKEN,
        REVIEWER_TOKEN,
    )
    response_evidence = {
        "comment": (comment_response.status_code, comment_response.text),
        "approve": (approve_response.status_code, approve_response.text),
    }
    assert comment_response.status_code < 500, response_evidence
    assert approve_response.status_code < 500, response_evidence

    # Reconstruct every projection and durable fact from fresh SQLite handles.
    await system.engine.dispose()
    detail_response = await system.client.get(
        f"/api/v1/admin/review/submissions/{submission_id}",
        headers=reviewer_headers,
    )
    timeline_response = await system.client.get(
        f"/api/v1/review/submissions/{submission_id}/timeline",
        headers=author_headers,
    )
    workspace_response = await system.client.get(
        f"/api/v1/review/submissions/{submission_id}/workspace",
        headers=author_headers,
    )
    notification_response = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    plugin_response = await system.client.get(f"/api/v1/plugins/slug/{SLUG}")
    assert detail_response.status_code == 200, detail_response.text
    assert timeline_response.status_code == 200, timeline_response.text
    assert workspace_response.status_code == 200, workspace_response.text
    assert notification_response.status_code == 200, notification_response.text

    detail = detail_response.json()
    timeline = timeline_response.json()
    workspace = workspace_response.json()
    api_notifications = notification_response.json()
    projected_comments = [
        comment
        for review_case in detail["review_cases"]
        for comment in review_case["comments"]
    ]
    projected_case = next(
        review_case
        for review_case in detail["review_cases"]
        if review_case["id"] == case_id
    )

    async with system.sessions() as database:
        author_id = await database.scalar(
            select(User.id).where(User.auth_user_id == AUTHOR_AUTH_USER_ID)
        )
        submission = await database.get(PluginSubmission, submission_id)
        review_case = await database.get(PluginReviewCase, case_id)
        comments = (
            await database.execute(
                select(PluginReviewComment)
                .where(PluginReviewComment.case_id == case_id)
                .order_by(PluginReviewComment.id)
            )
        ).scalars().all()
        events = (
            await database.execute(
                select(PluginReviewEvent)
                .where(PluginReviewEvent.submission_id == submission_id)
                .order_by(PluginReviewEvent.id)
            )
        ).scalars().all()
        plugins = (
            await database.execute(select(Plugin).where(Plugin.slug == SLUG))
        ).scalars().all()
        notifications = (
            await database.execute(
                select(Notification)
                .where(Notification.user_id == author_id)
                .order_by(Notification.id)
            )
        ).scalars().all()

    assert author_id is not None
    assert submission is not None
    assert review_case is not None
    assert detail["status"] == submission.status.value
    assert detail["decision"] == (
        submission.decision.value if submission.decision else None
    )
    assert detail["plugin_id"] == submission.plugin_id
    assert detail["current_review_case_id"] == submission.current_review_case_id
    assert projected_case["status"] == review_case.status.value
    assert projected_case["decision"] == (
        review_case.decision.value if review_case.decision else None
    )
    assert [item["id"] for item in projected_comments] == [
        item.id for item in comments
    ]
    for projected, durable in zip(projected_comments, comments, strict=True):
        assert projected["body"] == durable.body == comment_body
        assert projected["severity"] == durable.severity.value == "major"
        assert projected["is_resolved"] == durable.is_resolved is False

    assert [item["id"] for item in detail["events"]] == [
        item.id for item in events
    ]
    assert [item["event_type"] for item in detail["events"]] == [
        item.event_type.value for item in events
    ]
    durable_review_event_pairs = {
        (event.event_type.value, event.id) for event in events
    }
    timeline_review_items = [
        item
        for item in timeline
        if item["kind"] in {event.value for event in ReviewEventType}
    ]
    timeline_review_pairs = {
        (item["kind"], item["source_id"])
        for item in timeline_review_items
    }
    workspace_review_items = [
        item
        for group in workspace["activity"]["groups"]
        for item in group["items"]
        if item["kind"] in {event.value for event in ReviewEventType}
    ]
    workspace_review_pairs = {
        (item["kind"], item["source_id"])
        for item in workspace_review_items
    }
    assert len(timeline_review_items) == len(events)
    assert len(workspace_review_items) == len(events)
    assert timeline_review_pairs == durable_review_event_pairs
    assert workspace_review_pairs == durable_review_event_pairs
    assert len(workspace["feedback"]) == len(comments)
    assert {item["id"] for item in workspace["feedback"]} == {
        item.id for item in comments
    }

    database_notifications_by_id = {item.id: item for item in notifications}
    api_notifications_by_id = {item["id"]: item for item in api_notifications}
    assert len(api_notifications) == len(notifications)
    assert len(api_notifications_by_id) == len(api_notifications)
    assert set(api_notifications_by_id) == set(database_notifications_by_id)
    for notification_id, durable in database_notifications_by_id.items():
        projected = api_notifications_by_id[notification_id]
        assert projected["user_id"] == durable.user_id == author_id
        assert projected["type"] == durable.type == "review_handoff"
        assert projected["title"] == durable.title
        assert projected["content"] == durable.content
        assert projected["target_url"] == durable.target_url
        assert projected["is_read"] == durable.is_read is False

    await assert_real_sqlite_is_healthy(system)

    comment_won = comment_response.status_code == 201
    approval_won = approve_response.status_code == 200
    event_types = [event.event_type for event in events]
    notification_titles = [item.title for item in notifications]

    if comment_won and approval_won:
        assert comment_response.json()["id"] == comments[0].id
        assert approve_response.json()["plugin_id"] == plugins[0].id
        assert submission.status == SubmissionStatus.CLOSED
        assert submission.decision == ReviewDecision.APPROVED
        assert review_case.status == ReviewCaseStatus.CLOSED
        assert review_case.decision == ReviewDecision.APPROVED
        assert len(comments) == 1
        assert len(plugins) == 1
        assert plugins[0].status == PluginStatus.APPROVED
        assert plugin_response.status_code == 200
        assert plugin_response.json()["id"] == plugins[0].id
        assert event_types[:3] == [
            ReviewEventType.DRAFT_CREATED,
            ReviewEventType.SUBMITTED,
            ReviewEventType.REVIEW_STARTED,
        ]
        assert set(event_types[3:]) == {
            ReviewEventType.COMMENTED,
            ReviewEventType.APPROVED,
        }
        assert len(event_types) == 5
        assert notification_titles[0] == "插件申请已开始审核"
        assert set(notification_titles[1:]) == {
            "插件申请需要修改",
            "插件申请已通过",
        }
        assert len(notification_titles) == 3
        assert {item.dedupe_key for item in notifications} == {
            f"review:{submission_id}:case:{case_id}:started",
            f"review:{submission_id}:comment:{comments[0].id}:blocking",
            f"review:{submission_id}:case:{case_id}:approved",
        }
        assert workspace["overview"]["unresolved_feedback_count"] == 1
        assert workspace["overview"]["current_feedback_action_count"] == 0
        assert workspace["feedback"][0]["disposition"] == "historical"
        assert workspace["feedback"][0]["actionable"] is False
        pytest.xfail(
            "Project-N-E-K-O/N.E.K.O-PluginMarket#64: blocking comment and "
            "approval can both win one open case"
        )

    assert comment_won != approval_won, response_evidence
    if comment_won:
        assert approve_response.status_code in {400, 409}, response_evidence
        assert submission.status == SubmissionStatus.IN_REVIEW
        assert submission.decision is None
        assert submission.plugin_id is None
        assert review_case.status == ReviewCaseStatus.OPEN
        assert review_case.decision is None
        assert len(comments) == 1
        assert plugins == []
        assert plugin_response.status_code == 404
        assert event_types == [
            ReviewEventType.DRAFT_CREATED,
            ReviewEventType.SUBMITTED,
            ReviewEventType.REVIEW_STARTED,
            ReviewEventType.COMMENTED,
        ]
        assert notification_titles == [
            "插件申请已开始审核",
            "插件申请需要修改",
        ]
        assert [item.dedupe_key for item in notifications] == [
            f"review:{submission_id}:case:{case_id}:started",
            f"review:{submission_id}:comment:{comments[0].id}:blocking",
        ]
        assert workspace["overview"]["unresolved_feedback_count"] == 1
        assert workspace["overview"]["current_feedback_action_count"] == 1
        assert workspace["feedback"][0]["disposition"] == "current_action"
        assert workspace["feedback"][0]["actionable"] is True
    else:
        assert comment_response.status_code in {400, 409}, response_evidence
        assert submission.status == SubmissionStatus.CLOSED
        assert submission.decision == ReviewDecision.APPROVED
        assert review_case.status == ReviewCaseStatus.CLOSED
        assert review_case.decision == ReviewDecision.APPROVED
        assert comments == []
        assert len(plugins) == 1
        assert plugins[0].status == PluginStatus.APPROVED
        assert plugin_response.status_code == 200
        assert plugin_response.json()["id"] == plugins[0].id
        assert event_types == [
            ReviewEventType.DRAFT_CREATED,
            ReviewEventType.SUBMITTED,
            ReviewEventType.REVIEW_STARTED,
            ReviewEventType.APPROVED,
        ]
        assert notification_titles == [
            "插件申请已开始审核",
            "插件申请已通过",
        ]
        assert [item.dedupe_key for item in notifications] == [
            f"review:{submission_id}:case:{case_id}:started",
            f"review:{submission_id}:case:{case_id}:approved",
        ]
        assert workspace["overview"]["unresolved_feedback_count"] == 0
        assert workspace["overview"]["current_feedback_action_count"] == 0
        assert workspace["feedback"] == []
