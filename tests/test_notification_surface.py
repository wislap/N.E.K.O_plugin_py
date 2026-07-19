import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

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
