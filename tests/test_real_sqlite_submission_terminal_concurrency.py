from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from app.core import security as security_module
from app.models import (
    Notification,
    Plugin,
    PluginReviewCase,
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
    real_sqlite_market,
)


pytestmark = pytest.mark.asyncio
OWNER_TOKEN = "terminal-race-owner-token"
REVIEWER_TOKEN = "terminal-race-reviewer-token"


def _introspection(token: str) -> dict:
    identities = {
        OWNER_TOKEN: (
            "auth-terminal-race-owner",
            "kratos-terminal-race-owner",
            "terminal-race-owner",
        ),
        REVIEWER_TOKEN: (
            "auth-terminal-race-reviewer",
            "kratos-terminal-race-reviewer",
            "terminal-race-reviewer",
        ),
    }
    identity = identities.get(token)
    if identity is None:
        return {"active": False}
    auth_user_id, identity_id, username = identity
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


async def test_concurrent_approve_and_reject_have_one_durable_terminal_winner(
    real_sqlite_market: RealSqliteMarket,
    monkeypatch,
):
    """One review case cannot acquire both terminal decisions."""
    system = real_sqlite_market

    async def fake_introspect(token: str) -> dict:
        return _introspection(token)

    async def fake_fetch_access(auth_user_id: str | None) -> set[str]:
        if auth_user_id == "auth-terminal-race-reviewer":
            return {"plugin:review"}
        return set()

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)
    monkeypatch.setattr(
        security_module.auth_authorization_service,
        "_fetch_access",
        fake_fetch_access,
    )

    draft_response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=authorization(OWNER_TOKEN),
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_terminal_race",
            "plugin_name": "Terminal Race",
            "plugin_slug": "terminal_race",
            "description": "Approve and reject must have one durable winner.",
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    draft = draft_response.json()
    submit_response = await system.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=authorization(OWNER_TOKEN),
        json={"note": "Ready for terminal decision contention."},
    )
    assert submit_response.status_code == 200, submit_response.text
    async with system.sessions() as database:
        await record_deterministic_review_evidence(
            database,
            submit_response.json()["current_snapshot_id"],
        )
    start_response = await system.client.post(
        f"/api/v1/admin/review/submissions/{draft['id']}/start",
        headers=authorization(REVIEWER_TOKEN),
        json={"note": "Start the terminal decision race."},
    )
    assert start_response.status_code == 200, start_response.text
    case_id = start_response.json()["current_review_case_id"]

    gate_response = await system.client.get(
        f"/api/v1/admin/review/submissions/{draft['id']}/approval-gate",
        headers=authorization(REVIEWER_TOKEN),
    )
    assert gate_response.status_code == 200, gate_response.text
    assert gate_response.json()["can_approve"] is True, gate_response.text

    # Synchronize both client coroutines before they enter the public HTTP
    # boundary. This is start-line contention pressure, not a hook inside the
    # product's transaction or critical section.
    start_barrier = asyncio.Barrier(2)

    async def race_terminal_request(path: str, summary: str):
        await start_barrier.wait()
        return await system.client.post(
            path,
            headers=authorization(REVIEWER_TOKEN),
            json={"summary": summary},
        )

    approve_response, reject_response = await asyncio.gather(
        race_terminal_request(
            f"/api/v1/admin/review/cases/{case_id}/approve",
            "Approve wins only if it claims the case.",
        ),
        race_terminal_request(
            f"/api/v1/admin/review/cases/{case_id}/reject",
            "Reject wins only if it claims the case.",
        ),
    )

    # Force every observation below through newly opened SQLite connections.
    await system.engine.dispose()

    detail_response = await system.client.get(
        f"/api/v1/admin/review/submissions/{draft['id']}",
        headers=authorization(REVIEWER_TOKEN),
    )
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["status"] == "closed"
    assert detail["decision"] in {"approved", "rejected"}
    assert detail["current_review_case_id"] == case_id

    notification_response = await system.client.get(
        "/api/v1/notifications",
        headers=authorization(OWNER_TOKEN),
    )
    assert notification_response.status_code == 200, notification_response.text
    api_terminal_notifications = [
        notification
        for notification in notification_response.json()
        if notification["title"] in {"插件申请已通过", "插件申请未通过"}
        and notification["target_url"] == f"/my/plugins?submission={draft['id']}"
    ]

    terminal_events = [
        event
        for event in detail["events"]
        if event["event_type"] in {"approved", "rejected"}
    ]

    async with system.sessions() as database:
        submission = await database.get(PluginSubmission, draft["id"])
        review_case = await database.get(PluginReviewCase, case_id)
        owner_id = await database.scalar(
            select(User.id).where(
                User.auth_user_id == "auth-terminal-race-owner"
            )
        )
        plugins = (
            await database.execute(
                select(Plugin).where(Plugin.slug == "terminal_race")
            )
        ).scalars().all()
        durable_terminal_events = (
            await database.execute(
                select(PluginReviewEvent).where(
                    PluginReviewEvent.submission_id == draft["id"],
                    PluginReviewEvent.event_type.in_(
                        [ReviewEventType.APPROVED, ReviewEventType.REJECTED]
                    ),
                )
            )
        ).scalars().all()
        notifications = (
            await database.execute(
                select(Notification).where(
                    Notification.user_id == owner_id,
                    Notification.dedupe_key.in_(
                        [
                            f"review:{draft['id']}:case:{case_id}:approved",
                            f"review:{draft['id']}:case:{case_id}:rejected",
                        ]
                    ),
                )
            )
        ).scalars().all()
        review_case_count = await database.scalar(
            select(func.count(PluginReviewCase.id)).where(
                PluginReviewCase.submission_id == draft["id"]
            )
        )

    assert submission is not None
    assert review_case is not None
    assert submission.status == SubmissionStatus.CLOSED
    assert submission.decision in {ReviewDecision.APPROVED, ReviewDecision.REJECTED}
    assert submission.current_review_case_id == case_id
    assert review_case.status == ReviewCaseStatus.CLOSED
    assert review_case.decision == submission.decision
    assert detail["decision"] == submission.decision.value == review_case.decision.value
    assert review_case_count == 1

    if submission.decision == ReviewDecision.APPROVED:
        assert len(plugins) == 1
        assert plugins[0].id == submission.plugin_id
        assert plugins[0].status == PluginStatus.APPROVED
    else:
        assert plugins == []
        assert submission.plugin_id is None

    await assert_real_sqlite_is_healthy(system)
    terminal_event_types = {
        event.event_type.value for event in durable_terminal_events
    }
    response_statuses = [
        approve_response.status_code,
        reject_response.status_code,
    ]
    if len(durable_terminal_events) == 2:
        assert response_statuses == [200, 200]
        approve_body = approve_response.json()
        reject_body = reject_response.json()
        assert approve_body["status"] == "closed"
        assert approve_body["decision"] == "approved"
        assert reject_body["status"] == "closed"
        assert reject_body["decision"] == "rejected"
        assert terminal_event_types == {"approved", "rejected"}
        assert {
            event["event_type"] for event in terminal_events
        } == terminal_event_types
        assert len(terminal_events) == 2
        assert submission.decision == ReviewDecision.APPROVED
        assert len(plugins) == 1
        assert approve_body["plugin_id"] == plugins[0].id
        assert reject_body["plugin_id"] is None

        expected_notification_titles = {
            f"review:{draft['id']}:case:{case_id}:approved": "插件申请已通过",
            f"review:{draft['id']}:case:{case_id}:rejected": "插件申请未通过",
        }
        assert len(notifications) == 2
        assert {
            notification.dedupe_key: notification.title
            for notification in notifications
        } == expected_notification_titles

        assert len(api_terminal_notifications) == 2
        database_notifications_by_id = {
            notification.id: notification for notification in notifications
        }
        api_notifications_by_id = {
            notification["id"]: notification
            for notification in api_terminal_notifications
        }
        assert set(api_notifications_by_id) == set(database_notifications_by_id)
        for notification_id, database_notification in (
            database_notifications_by_id.items()
        ):
            api_notification = api_notifications_by_id[notification_id]
            assert api_notification["user_id"] == database_notification.user_id
            assert api_notification["type"] == database_notification.type
            assert api_notification["title"] == database_notification.title
            assert api_notification["content"] == database_notification.content
            assert api_notification["target_url"] == database_notification.target_url
            assert api_notification["is_read"] == database_notification.is_read
        pytest.xfail(
            "#58 concurrent approve/reject both succeed and persist both terminal effects"
        )

    assert len(terminal_events) == 1
    assert terminal_events[0]["event_type"] == detail["decision"]
    assert len(durable_terminal_events) == 1
    assert durable_terminal_events[0].event_type.value == submission.decision.value
    assert len(notifications) == 1
    assert len(api_terminal_notifications) == 1
    assert api_terminal_notifications[0]["title"] == notifications[0].title
    assert notifications[0].dedupe_key == (
        f"review:{draft['id']}:case:{case_id}:{submission.decision.value}"
    )
    assert notifications[0].title == (
        "插件申请已通过"
        if submission.decision == ReviewDecision.APPROVED
        else "插件申请未通过"
    )
    assert sorted(response_statuses) == [200, 409], [
        (approve_response.status_code, approve_response.text),
        (reject_response.status_code, reject_response.text),
    ]
    if approve_response.status_code == 200:
        winner_response, loser_response = approve_response, reject_response
        expected_decision = "approved"
    else:
        winner_response, loser_response = reject_response, approve_response
        expected_decision = "rejected"
    assert winner_response.json()["status"] == "closed"
    assert winner_response.json()["decision"] == expected_decision
    assert detail["decision"] == expected_decision
    assert submission.decision.value == expected_decision
    assert review_case.decision.value == expected_decision
    assert loser_response.status_code == 409
    assert "状态已变化" in loser_response.json()["detail"]
