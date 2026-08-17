from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.core import security as security_module
from app.models import (
    Notification,
    PluginReviewComment,
    PluginReviewEvent,
    ReviewEventType,
    User,
)
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    real_sqlite_market,  # noqa: F401
)

pytestmark = pytest.mark.asyncio
AUTHOR_TOKEN = "comment-race-author-token"
REVIEWER_TOKEN = "comment-race-reviewer-token"
AUTHOR_AUTH_USER_ID = "auth-comment-race-author"
REVIEWER_AUTH_USER_ID = "auth-comment-race-reviewer"
COMMENT_ADDED_TITLE = "插件投稿有新的审核意见"
COMMENT_REOPENED_TITLE = "一条审核意见被重新打开"
COMMENT_NOTIFICATION_CONTENT = {
    COMMENT_ADDED_TITLE: "审核员新增了一条审核意见，请查看详情并按意见处理。",
    COMMENT_REOPENED_TITLE: (
        "审核员重新打开了一条已解决的审核意见，请查看详情并继续处理。"
    ),
}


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


async def test_concurrent_reopen_of_one_resolved_comment_has_one_transition_winner(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
):
    """A resolved blocking comment can be reopened exactly once."""
    system = real_sqlite_market
    token_claims = {
        AUTHOR_TOKEN: _introspection(
            auth_user_id=AUTHOR_AUTH_USER_ID,
            identity_id="kratos-comment-race-author",
            username="comment-race-author",
        ),
        REVIEWER_TOKEN: _introspection(
            auth_user_id=REVIEWER_AUTH_USER_ID,
            identity_id="kratos-comment-race-reviewer",
            username="comment-race-reviewer",
        ),
    }

    async def fake_introspect(token: str) -> dict:
        return token_claims.get(token, {"active": False})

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
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_comment_race",
            "plugin_name": "Comment Reopen Race",
            "plugin_slug": "comment_race",
            "description": "A reopened blocking comment must have one durable transition.",
            "submitted_ref": "main",
            "resolved_commit": "c" * 40,
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    submission_id = draft_response.json()["id"]

    submitted_response = await system.client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=author_headers,
        json={"note": "Ready for the comment transition review."},
    )
    assert submitted_response.status_code == 200, submitted_response.text

    # Materialize the reviewer Market User through the authenticated public API.
    reviewer_notifications = await system.client.get(
        "/api/v1/notifications",
        headers=reviewer_headers,
    )
    assert reviewer_notifications.status_code == 200
    assert reviewer_notifications.json() == []

    started_response = await system.client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=reviewer_headers,
        json={"note": "Start the comment state-machine review."},
    )
    assert started_response.status_code == 200, started_response.text
    case_id = started_response.json()["current_review_case_id"]

    comment_body = "The permission declaration is incomplete and blocks approval."
    comment_response = await system.client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=reviewer_headers,
        json={
            "severity": "major",
            "target_area": "security",
            "target_ref": "plugin.toml",
            "body": comment_body,
        },
    )
    assert comment_response.status_code == 201, comment_response.text
    comment_id = comment_response.json()["id"]

    resolved_response = await system.client.post(
        f"/api/v1/admin/review/comments/{comment_id}/resolve",
        headers=reviewer_headers,
    )
    assert resolved_response.status_code == 200, resolved_response.text
    assert resolved_response.json()["is_resolved"] is True

    before_race_notifications = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    assert before_race_notifications.status_code == 200
    baseline_comment_notifications = [
        item
        for item in before_race_notifications.json()
        if item["title"] in COMMENT_NOTIFICATION_CONTENT
    ]
    assert [item["title"] for item in baseline_comment_notifications] == [
        COMMENT_ADDED_TITLE
    ]

    # Synchronize at the public HTTP boundary. No product transaction hook or
    # internal service collaborator is mocked.
    start_barrier = asyncio.Barrier(2)

    async def reopen_comment():
        await start_barrier.wait()
        return await system.client.post(
            f"/api/v1/admin/review/comments/{comment_id}/reopen",
            headers=reviewer_headers,
        )

    reopen_responses = await asyncio.gather(reopen_comment(), reopen_comment())

    replay_response = await system.client.post(
        f"/api/v1/admin/review/comments/{comment_id}/reopen",
        headers=reviewer_headers,
    )
    assert replay_response.status_code == 200, replay_response.text
    assert replay_response.json()["is_resolved"] is False

    # All projections below must be reconstructed from fresh SQLite connections.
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
    notifications_response = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    assert detail_response.status_code == 200, detail_response.text
    assert timeline_response.status_code == 200, timeline_response.text
    assert workspace_response.status_code == 200, workspace_response.text
    assert notifications_response.status_code == 200, notifications_response.text

    detail = detail_response.json()
    comments = [
        comment
        for review_case in detail["review_cases"]
        for comment in review_case["comments"]
        if comment["id"] == comment_id
    ]
    assert len(comments) == 1
    assert comments[0]["body"] == comment_body
    assert comments[0]["is_resolved"] is False
    assert comments[0]["resolved_by"] is None
    assert comments[0]["resolved_at"] is None

    timeline_reopens = [
        item
        for item in timeline_response.json()
        if item["kind"] == "comment_reopened"
        and item["metadata"].get("comment_id") == comment_id
    ]
    workspace = workspace_response.json()
    feedback = [item for item in workspace["feedback"] if item["id"] == comment_id]
    assert len(feedback) == 1
    assert feedback[0]["body"] == comment_body
    assert feedback[0]["is_resolved"] is False
    assert feedback[0]["disposition"] == "current_action"
    assert feedback[0]["actionable"] is True
    assert workspace["overview"]["unresolved_feedback_count"] == 1
    assert workspace["overview"]["current_feedback_action_count"] == 1
    workspace_activity_reopens = [
        item
        for group in workspace["activity"]["groups"]
        for item in group["items"]
        if item["kind"] == "comment_reopened"
        and item["metadata"].get("comment_id") == comment_id
    ]

    api_comment_notifications = [
        item
        for item in notifications_response.json()
        if item["title"] in COMMENT_NOTIFICATION_CONTENT
        and item["target_url"] == (
            f"/my/plugins?submission={submission_id}"
            f"&section=feedback&finding={comment_id}"
        )
    ]

    async with system.sessions() as database:
        author_id = await database.scalar(
            select(User.id).where(User.auth_user_id == AUTHOR_AUTH_USER_ID)
        )
        durable_comment = await database.get(PluginReviewComment, comment_id)
        reopened_events = (
            await database.execute(
                select(PluginReviewEvent).where(
                    PluginReviewEvent.submission_id == submission_id,
                    PluginReviewEvent.case_id == case_id,
                    PluginReviewEvent.event_type == ReviewEventType.COMMENT_REOPENED,
                )
            )
        ).scalars().all()
        comment_events = (
            await database.execute(
                select(PluginReviewEvent).where(
                    PluginReviewEvent.submission_id == submission_id,
                    PluginReviewEvent.case_id == case_id,
                    PluginReviewEvent.payload["comment_id"].as_integer() == comment_id,
                )
            )
        ).scalars().all()
        durable_comment_notifications = (
            await database.execute(
                select(Notification).where(
                    Notification.user_id == author_id,
                    Notification.title.in_(tuple(COMMENT_NOTIFICATION_CONTENT)),
                    Notification.target_url
                    == (
                        f"/my/plugins?submission={submission_id}"
                        f"&section=feedback&finding={comment_id}"
                    ),
                )
            )
        ).scalars().all()

    assert durable_comment is not None
    assert durable_comment.body == comment_body
    assert durable_comment.is_resolved is False
    assert durable_comment.resolved_by is None
    assert durable_comment.resolved_at is None
    comment_event_types = [event.event_type for event in comment_events]
    assert comment_event_types.count(ReviewEventType.COMMENTED) == 1
    assert comment_event_types.count(ReviewEventType.COMMENT_RESOLVED) == 1
    assert comment_event_types.count(ReviewEventType.COMMENT_REOPENED) == len(
        reopened_events
    )
    assert len(comment_events) == 2 + len(reopened_events)
    assert {
        item["id"] for item in api_comment_notifications
    } == {
        item.id for item in durable_comment_notifications
    }
    assert all(
        item["type"] == "review_handoff"
        and item["content"] == COMMENT_NOTIFICATION_CONTENT[item["title"]]
        for item in api_comment_notifications
    )
    assert all(
        item.type == "review_handoff"
        and item.content == COMMENT_NOTIFICATION_CONTENT[item.title]
        for item in durable_comment_notifications
    )
    assert {
        item.dedupe_key for item in durable_comment_notifications
    } == {
        f"review:{submission_id}:comment:{comment_id}:added",
        *(
            f"review:{submission_id}:comment:{comment_id}:reopened:{event.id}"
            for event in reopened_events
        ),
    }
    await assert_real_sqlite_is_healthy(system)

    response_statuses = sorted(response.status_code for response in reopen_responses)
    if (
        response_statuses == [200, 200]
        and len(reopened_events) == 2
        and len(timeline_reopens) == 2
        and len(workspace_activity_reopens) == 2
        and len(durable_comment_notifications) == 3
        and len(api_comment_notifications) == 3
    ):
        assert all(response.json()["is_resolved"] is False for response in reopen_responses)
        assert {
            event.payload.get("comment_id") for event in reopened_events
        } == {comment_id}
        assert {item["source_id"] for item in timeline_reopens} == {
            event.id for event in reopened_events
        }
        assert {item["source_id"] for item in workspace_activity_reopens} == {
            event.id for event in reopened_events
        }
    assert response_statuses == [200, 409], [
        (response.status_code, response.text) for response in reopen_responses
    ]
    winner = next(response for response in reopen_responses if response.status_code == 200)
    loser = next(response for response in reopen_responses if response.status_code == 409)
    assert winner.json()["is_resolved"] is False
    assert "状态已变化" in loser.json()["detail"]
    assert len(reopened_events) == 1
    assert len(timeline_reopens) == 1
    assert len(workspace_activity_reopens) == 1
    assert timeline_reopens[0]["source_id"] == reopened_events[0].id
    assert workspace_activity_reopens[0]["source_id"] == reopened_events[0].id
    assert reopened_events[0].payload["comment_id"] == comment_id
    assert len(durable_comment_notifications) == 2
    assert len(api_comment_notifications) == 2
