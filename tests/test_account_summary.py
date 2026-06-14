from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import utc_now
from app.models.plugin_submission import PluginSubmission, ReviewDecision, SubmissionStatus
from app.models.user_plugin_install import UserPluginInstall
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


async def test_account_summary_rejects_missing_internal_token(client: AsyncClient):
    response = await client.get("/api/v1/internal/account-summary/by-ory-subject/test:owner")

    assert response.status_code == 403


async def test_account_summary_rejects_invalid_internal_token(client: AsyncClient):
    response = await client.get(
        "/api/v1/internal/account-summary/by-ory-subject/test:owner",
        headers={"x-internal-token": "not-the-shared-token"},
    )

    assert response.status_code == 403


async def test_account_summary_returns_market_activity(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    user = await create_test_user(db_session, username="owner")
    user.display_name = "Owner Cat"
    user.created_at = utc_now() - timedelta(days=8)
    plugin = await make_plugin(author=user, slug="orbit-tools", name="Orbit Tools")
    plugin.download_count = 12
    plugin.likes = 5
    plugin.published_at = utc_now() - timedelta(days=2)
    db_session.add(
        UserPluginInstall(
            user_id=user.id,
            plugin_id=plugin.id,
            version="1.0.0",
            last_seen_at=utc_now(),
        )
    )
    db_session.add_all(
        [
            PluginSubmission(author_id=user.id, status=SubmissionStatus.DRAFT),
            PluginSubmission(author_id=user.id, status=SubmissionStatus.IN_REVIEW),
            PluginSubmission(
                author_id=user.id,
                status=SubmissionStatus.CLOSED,
                decision=ReviewDecision.REJECTED,
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["market_user"]["username"] == "owner"
    assert body["market_user"]["display_name"] == "Owner Cat"
    assert body["market_user"]["member_days"] >= 9
    assert body["creator"]["published_plugins"] == 1
    assert body["creator"]["total_downloads"] == 12
    assert body["creator"]["total_likes"] == 5
    assert body["creator"]["latest_plugin"]["slug"] == "orbit-tools"
    assert body["library"]["installed_plugins"] == 1
    assert [item["id"] for item in body["attention"]] == [
        "market-submissions-rejected",
        "market-submissions-draft",
        "market-submissions-pending",
    ]


async def test_account_summary_returns_404_for_unknown_subject(client: AsyncClient):
    response = await client.get(
        "/api/v1/internal/account-summary/by-ory-subject/missing-subject",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 404


async def test_account_summary_does_not_expose_soft_deleted_market_user(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(db_session, username="deleted-owner")
    user.deleted_at = utc_now()
    await db_session.commit()

    response = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 404
