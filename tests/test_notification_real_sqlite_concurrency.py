from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import sqlite3
from pathlib import Path

import pytest

from app.core import security as security_module
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    real_sqlite_market,
)


pytestmark = pytest.mark.asyncio

AUTHOR_TOKEN = "notification-real-sqlite-author-token"
REVIEWER_TOKEN = "notification-real-sqlite-reviewer-token"
AUTHOR_AUTH_USER_ID = "notification-real-sqlite-author"
REVIEWER_AUTH_USER_ID = "notification-real-sqlite-reviewer"


def authorization(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def normalized_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def introspection_payload(
    *,
    auth_user_id: str,
    identity_id: str,
    email: str,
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
            "email": email,
            "email_verified": True,
            "name": username,
            "preferred_username": username,
        },
    }


async def create_submitted_review(
    system: RealSqliteMarket,
    *,
    author_headers: dict[str, str],
) -> dict:
    draft_response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=author_headers,
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_notification_wal",
            "plugin_name": "Notification WAL Lifecycle",
            "plugin_slug": "notification_wal",
            "description": "Exercise durable review notifications on migrated SQLite.",
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
        },
    )
    assert draft_response.status_code == 201, draft_response.text

    draft = draft_response.json()
    submit_response = await system.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=author_headers,
        json={"note": "Ready for the notification durability review."},
    )
    assert submit_response.status_code == 200, submit_response.text
    assert submit_response.json()["status"] == "submitted"
    return submit_response.json()


async def test_review_notification_remains_one_durable_audit_row_under_concurrent_ui_actions(
    real_sqlite_market: RealSqliteMarket,
    monkeypatch,
):
    """One legal review handoff remains isolated and durable after concurrent UI actions."""
    system = real_sqlite_market
    token_claims = {
        AUTHOR_TOKEN: introspection_payload(
            auth_user_id=AUTHOR_AUTH_USER_ID,
            identity_id="kratos-notification-author",
            email="notification-author@example.test",
            username="notification-author",
        ),
        REVIEWER_TOKEN: introspection_payload(
            auth_user_id=REVIEWER_AUTH_USER_ID,
            identity_id="kratos-notification-reviewer",
            email="notification-reviewer@example.test",
            username="notification-reviewer",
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
    submitted = await create_submitted_review(system, author_headers=author_headers)

    # This public request materializes the reviewer Market User from Auth. The
    # reviewer role itself remains owned by the mocked Auth authorization boundary.
    reviewer_initial = await system.client.get(
        "/api/v1/notifications",
        headers=reviewer_headers,
    )
    assert reviewer_initial.status_code == 200
    assert reviewer_initial.json() == []

    started = await system.client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=reviewer_headers,
        json={"note": "Start one legal author-to-reviewer handoff."},
    )
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "in_review"
    case_id = started.json()["current_review_case_id"]
    assert isinstance(case_id, int)

    author_list = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    author_unread = await system.client.get(
        "/api/v1/notifications/unread-count",
        headers=author_headers,
    )
    reviewer_list = await system.client.get(
        "/api/v1/notifications",
        headers=reviewer_headers,
    )
    reviewer_unread = await system.client.get(
        "/api/v1/notifications/unread-count",
        headers=reviewer_headers,
    )
    assert author_list.status_code == author_unread.status_code == 200
    assert reviewer_list.status_code == reviewer_unread.status_code == 200
    assert author_unread.json() == {"count": 1}
    assert reviewer_list.json() == []
    assert reviewer_unread.json() == {"count": 0}

    notifications = author_list.json()
    assert len(notifications) == 1
    notification = notifications[0]
    assert notification["type"] == "review_handoff"
    assert notification["title"] == "插件申请已开始审核"
    assert notification["target_url"] == (
        f"/my/plugins?submission={submitted['id']}&section=overview"
    )
    assert notification["is_read"] is False
    notification_id = notification["id"]

    forbidden = await system.client.post(
        f"/api/v1/notifications/{notification_id}/dismiss",
        headers=reviewer_headers,
    )
    assert forbidden.status_code == 404
    author_after_forbidden, unread_after_forbidden = await asyncio.gather(
        system.client.get("/api/v1/notifications", headers=author_headers),
        system.client.get(
            "/api/v1/notifications/unread-count",
            headers=author_headers,
        ),
    )
    assert [item["id"] for item in author_after_forbidden.json()] == [notification_id]
    assert unread_after_forbidden.json() == {"count": 1}

    operations = []
    for _ in range(4):
        operations.extend(
            [
                ("list", system.client.get(
                    "/api/v1/notifications",
                    headers=author_headers,
                )),
                ("unread", system.client.get(
                    "/api/v1/notifications/unread-count",
                    headers=author_headers,
                )),
                ("read_all", system.client.post(
                    "/api/v1/notifications/read-all",
                    headers=author_headers,
                )),
                ("dismiss", system.client.post(
                    f"/api/v1/notifications/{notification_id}/dismiss",
                    headers=author_headers,
                )),
            ]
        )
    responses = await asyncio.gather(*(request for _, request in operations))
    dismiss_payloads = []

    for (operation, _), response in zip(operations, responses, strict=True):
        assert response.status_code == 200, (operation, response.text)
        if operation == "list":
            visible = response.json()
            assert len(visible) in {0, 1}
            if visible:
                assert visible[0]["id"] == notification_id
                assert visible[0]["type"] == "review_handoff"
                assert visible[0]["title"] == "插件申请已开始审核"
                assert visible[0]["target_url"] == (
                    f"/my/plugins?submission={submitted['id']}&section=overview"
                )
                assert isinstance(visible[0]["is_read"], bool)
        elif operation == "unread":
            assert response.json() in ({"count": 0}, {"count": 1})
        elif operation == "read_all":
            assert response.json() in (
                {"success": True, "message": "已标记 0 条通知为已读"},
                {"success": True, "message": "已标记 1 条通知为已读"},
            )
        elif operation == "dismiss":
            payload = response.json()
            dismiss_payloads.append(payload)
            assert payload["id"] == notification_id
            assert payload["is_read"] is True
            assert payload["read_at"] is not None
            assert payload["dismissed_at"] is not None

    dismissed_times = {
        normalized_timestamp(payload["dismissed_at"])
        for payload in dismiss_payloads
    }
    read_times = {
        normalized_timestamp(payload["read_at"])
        for payload in dismiss_payloads
    }
    assert len(dismissed_times) == 1
    assert len(read_times) == 1

    hidden = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    unread_after = await system.client.get(
        "/api/v1/notifications/unread-count",
        headers=author_headers,
    )
    assert hidden.status_code == unread_after.status_code == 200
    assert hidden.json() == []
    assert unread_after.json() == {"count": 0}

    await system.engine.dispose()
    hidden_after_new_backend_connection = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    assert hidden_after_new_backend_connection.status_code == 200
    assert hidden_after_new_backend_connection.json() == []
    await assert_real_sqlite_is_healthy(system)

    # The UI intentionally hides dismissed rows, so a brand-new SQLite client
    # is the final audit/durability observation seam.
    database_path = Path(system.engine.url.database)
    with sqlite3.connect(database_path) as audit_database:
        audit_database.execute("PRAGMA foreign_keys=ON")
        row = audit_database.execute(
            """
            SELECT n.id, n.type, n.title, n.is_read, n.read_at, n.dismissed_at,
                   n.dedupe_key, u.auth_user_id
            FROM notifications AS n
            JOIN users AS u ON u.id = n.user_id
            WHERE n.id = ?
            """,
            (notification_id,),
        ).fetchone()
        author_notification_count = audit_database.execute(
            """
            SELECT COUNT(*)
            FROM notifications AS n
            JOIN users AS u ON u.id = n.user_id
            WHERE u.auth_user_id = ?
            """,
            (AUTHOR_AUTH_USER_ID,),
        ).fetchone()[0]
        reviewer_notification_count = audit_database.execute(
            """
            SELECT COUNT(*)
            FROM notifications AS n
            JOIN users AS u ON u.id = n.user_id
            WHERE u.auth_user_id = ?
            """,
            (REVIEWER_AUTH_USER_ID,),
        ).fetchone()[0]

    assert row is not None
    (
        persisted_id,
        persisted_type,
        persisted_title,
        persisted_is_read,
        persisted_read_at,
        persisted_dismissed_at,
        persisted_dedupe_key,
        persisted_auth_user_id,
    ) = row
    assert persisted_id == notification_id
    assert persisted_type == "review_handoff"
    assert persisted_title == "插件申请已开始审核"
    assert persisted_is_read == 1
    assert persisted_read_at is not None
    assert persisted_dismissed_at is not None
    assert normalized_timestamp(persisted_read_at) == next(iter(read_times))
    assert normalized_timestamp(persisted_dismissed_at) == next(
        iter(dismissed_times)
    )
    assert persisted_dedupe_key == (
        f"review:{submitted['id']}:case:{case_id}:started"
    )
    assert persisted_auth_user_id == AUTHOR_AUTH_USER_ID
    assert author_notification_count == 1
    assert reviewer_notification_count == 0
