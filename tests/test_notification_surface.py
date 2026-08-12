import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification
from app.models.system_setting import SystemSetting
from app.services.notification_service import NotificationService
from app.services.system_setting_service import system_setting_service
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


def authorization(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def test_in_app_notification_workflow_remains_available(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(db_session, "notified", "notified@example.com")
    notification = NotificationService.add(
        db_session,
        user_id=user.id,
        type="review_result",
        title="审核完成",
        content="插件已通过审核",
        target_url="/account/plugins",
    )
    await db_session.commit()
    await db_session.refresh(notification)

    headers = authorization(user.username)

    listed = await client.get("/api/v1/notifications", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [notification.id]

    unread = await client.get("/api/v1/notifications/unread-count", headers=headers)
    assert unread.status_code == 200
    assert unread.json() == {"count": 1}

    marked = await client.post(
        f"/api/v1/notifications/{notification.id}/read",
        headers=headers,
    )
    assert marked.status_code == 200
    assert marked.json()["is_read"] is True

    all_read = await client.post("/api/v1/notifications/read-all", headers=headers)
    assert all_read.status_code == 200


async def test_notification_copy_is_rendered_for_the_request_language(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(db_session, "localized", "localized@example.com")
    NotificationService.add(
        db_session,
        user_id=user.id,
        type="plugin_reviewed",
        title_key="notifications.plugin_reviewed.title",
        content_key="notifications.plugin_reviewed.content",
        content_params={"plugin": "Keyboard Controller"},
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/notifications",
        headers={
            **authorization(user.username),
            "Accept-Language": "en-US,en;q=0.9",
        },
    )

    assert response.status_code == 200
    assert response.headers["Content-Language"] == "en-US"
    assert response.json()[0]["title"] == "New plugin review"
    assert response.json()[0]["content"] == "Your plugin “Keyboard Controller” received a new review."


async def test_user_can_dismiss_a_notification_without_deleting_its_audit_record(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(
        db_session,
        "notification_dismiss_owner",
        "notification-dismiss-owner@example.com",
    )
    other = await create_test_user(
        db_session,
        "notification_dismiss_other",
        "notification-dismiss-other@example.com",
    )
    notification = NotificationService.add(
        db_session,
        user_id=user.id,
        type="review.action_required",
        title="插件申请需要处理",
        target_url="/account/plugins",
    )
    await db_session.commit()
    await db_session.refresh(notification)

    forbidden = await client.post(
        f"/api/v1/notifications/{notification.id}/dismiss",
        headers=authorization(other.username),
    )
    assert forbidden.status_code == 404

    dismissed = await client.post(
        f"/api/v1/notifications/{notification.id}/dismiss",
        headers=authorization(user.username),
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["is_read"] is True
    assert dismissed.json()["read_at"] is not None
    assert dismissed.json()["dismissed_at"] is not None

    visible = await client.get(
        "/api/v1/notifications",
        headers=authorization(user.username),
    )
    unread = await client.get(
        "/api/v1/notifications/unread-count",
        headers=authorization(user.username),
    )
    assert visible.json() == []
    assert unread.json() == {"count": 0}

    persisted = await db_session.get(Notification, notification.id)
    assert persisted is not None
    assert persisted.dismissed_at is not None


async def test_notification_dedupe_key_reuses_the_existing_audit_record(
    db_session: AsyncSession,
):
    user = await create_test_user(
        db_session,
        "notification_dedupe_owner",
        "notification-dedupe-owner@example.com",
    )

    first = await NotificationService.add_once(
        db_session,
        user_id=user.id,
        type="review.started",
        title="插件申请已开始审核",
        target_url="/account/plugins",
        dedupe_key="review:42:case:7:started",
    )
    second = await NotificationService.add_once(
        db_session,
        user_id=user.id,
        type="review.started",
        title="插件申请已开始审核",
        target_url="/account/plugins",
        dedupe_key="review:42:case:7:started",
    )
    await db_session.commit()

    count = await db_session.scalar(
        select(func.count(Notification.id)).where(Notification.user_id == user.id)
    )
    assert first.id == second.id
    assert count == 1


async def test_market_mail_endpoints_are_removed(
    client: AsyncClient,
    db_session: AsyncSession,
):
    admin = await create_test_user(
        db_session,
        "mail_admin",
        "mail-admin@example.com",
        is_admin=True,
    )
    db_session.add(
        SystemSetting(
            key="smtp_host",
            value="legacy.example.com",
            group="smtp",
            description="retired legacy setting",
        )
    )
    await db_session.commit()
    headers = authorization(admin.username)

    checks = [
        (await client.post(
            "/api/v1/notifications/test",
            headers=headers,
            json={"to_email": "recipient@example.com"},
        ), 404),
        (await client.post(
            "/api/v1/notifications/review-result",
            headers=headers,
            json={
                "to_email": "recipient@example.com",
                "plugin_name": "Example",
                "plugin_version": "1.0.0",
                "review_status": "approved",
            },
        ), 404),
        (await client.get("/api/v1/notifications/email-status", headers=headers), 404),
        (await client.get("/api/v1/admin/settings/smtp", headers=headers), 405),
        (await client.put(
            "/api/v1/admin/settings/smtp",
            headers=headers,
            json={"value": "retired"},
        ), 404),
        (await client.post(
            "/api/v1/admin/settings/smtp/test",
            headers=headers,
            json={"to_email": "recipient@example.com"},
        ), 404),
        (await client.get("/api/v1/admin/settings/smtp/status", headers=headers), 404),
    ]

    for response, expected_status in checks:
        assert response.status_code == expected_status

    visible_settings = await client.get("/api/v1/admin/settings", headers=headers)
    assert visible_settings.status_code == 200
    assert all(
        not setting["key"].startswith("smtp_")
        for setting in visible_settings.json()["settings"]
    )

    with pytest.raises(ValueError, match="设置项已退役"):
        await system_setting_service.set_setting(
            db_session,
            "smtp_enabled",
            "true",
            updated_by=admin.id,
        )
