import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def test_log_admin_surface_no_longer_exposes_legacy_ai_sandbox(
    client: AsyncClient,
    db_session: AsyncSession,
):
    reviewer = await create_test_user(
        db_session,
        "legacy_ai_cleanup_reviewer",
        "legacy-ai-cleanup@example.com",
    )
    await grant_permission(db_session, reviewer, "system:logs")
    await grant_permission(db_session, reviewer, "system:settings")
    headers = auth(reviewer.username)

    stats_response = await client.get("/api/v1/admin/logs/stats", headers=headers)
    assert stats_response.status_code == 200
    stats = stats_response.json()
    assert "sandbox_logs" not in stats["current_counts"]
    assert "sandbox_logs_days" not in stats["retention_settings"]
    assert "sandbox_logs" not in stats["expiring_soon"]

    retention_response = await client.get(
        "/api/v1/admin/logs/retention-settings",
        headers=headers,
    )
    assert retention_response.status_code == 200
    assert "sandbox_log_retention_days" not in retention_response.json()

    cleanup_response = await client.post(
        "/api/v1/admin/logs/cleanup",
        headers=headers,
        json={"log_type": "sandbox"},
    )
    assert cleanup_response.status_code == 400
    assert cleanup_response.json()["detail"] == "未知的日志类型: sandbox"
