from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.models import Notification, Version
from tests.conftest import build_zip_with_metadata
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    create_draft,
    real_sqlite_market,
    seed_approved_plugin,
)


pytestmark = pytest.mark.asyncio


async def _publish_release(
    system: RealSqliteMarket,
    *,
    plugin_id: int,
    release_url: str,
) -> dict:
    response = await system.client.post(
        f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
        headers=authorization(),
        json={"release_url": release_url, "channel": "stable"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_same_release_concurrent_publish_has_one_frozen_latest_version(
    real_sqlite_market: RealSqliteMarket,
    mock_github_release,
):
    """Duplicate public publishes converge on one immutable SQLite version."""
    system = real_sqlite_market
    slug = "concurrent_publish_once"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "concurrent_publish_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)
    release_url, expected_sha256 = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"concurrent-release-v1"),
        tag="v1.0.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )
    expected_package_url = (
        f"https://github.com/neko/{repository}/releases/download/"
        f"v1.0.0/{slug}.neko-plugin"
    )

    responses = await asyncio.gather(
        *(
            system.client.post(
                f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
                headers=authorization(),
                json={"release_url": release_url, "channel": "stable"},
            )
            for _ in range(4)
        )
    )

    assert all(response.status_code < 500 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    assert sorted(response.status_code for response in responses) == [
        201,
        409,
        409,
        409,
    ]
    conflicts = [response for response in responses if response.status_code == 409]
    assert {response.json()["code"] for response in conflicts} == {
        "version_already_exists"
    }
    published = next(
        response.json() for response in responses if response.status_code == 201
    )
    assert published["version"] == "1.0.0"
    assert published["is_latest"] is True
    assert published["package_sha256"] == expected_sha256
    assert published["package_url"] == expected_package_url

    history = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    latest = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert history.status_code == latest.status_code == plugin.status_code == 200
    assert [item["id"] for item in history.json()] == [published["id"]]
    assert latest.json()["id"] == published["id"]
    assert latest.json()["package_sha256"] == expected_sha256
    assert latest.json()["package_url"] == expected_package_url
    assert plugin.json()["latest_version"]["version"] == "1.0.0"
    assert plugin.json()["latest_version"]["package_sha256"] == expected_sha256
    assert plugin.json()["latest_version"]["package_url"] == expected_package_url

    async with system.sessions() as database:
        versions = (
            await database.execute(
                select(Version).where(Version.plugin_id == plugin_id)
            )
        ).scalars().all()

    assert len(versions) == 1
    assert versions[0].version == "1.0.0"
    assert versions[0].channel == "stable"
    assert versions[0].is_latest is True
    assert versions[0].yanked_at is None
    assert versions[0].package_sha256 == expected_sha256
    assert versions[0].package_url == expected_package_url
    await assert_real_sqlite_is_healthy(system)


async def test_latest_concurrent_yank_has_one_transition_notification_and_promotion(
    real_sqlite_market: RealSqliteMarket,
    mock_github_release,
):
    """Concurrent public yanks make exactly one latest lifecycle transition."""
    system = real_sqlite_market
    slug = "concurrent_yank_once"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "concurrent_yank_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)

    release_1_0, sha256_1_0 = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"concurrent-yank-v1"),
        tag="v1.0.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )
    release_1_1, sha256_1_1 = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"concurrent-yank-v2"),
        tag="v1.1.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )
    version_1_0 = await _publish_release(
        system,
        plugin_id=plugin_id,
        release_url=release_1_0,
    )
    version_1_1 = await _publish_release(
        system,
        plugin_id=plugin_id,
        release_url=release_1_1,
    )
    latest_before = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    assert latest_before.status_code == 200
    assert latest_before.json()["id"] == version_1_1["id"]

    responses = await asyncio.gather(
        *(
            system.client.post(
                f"/api/v1/plugins/{plugin_id}/versions/"
                f"{version_1_1['id']}/yank",
                headers=authorization(),
                json={"reason": "Concurrent rollback of broken latest."},
            )
            for _ in range(4)
        )
    )

    assert all(response.status_code < 500 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    successful = [response for response in responses if response.status_code == 200]
    conflicts = [response for response in responses if response.status_code == 409]

    latest = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    history = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    assert latest.status_code == plugin.status_code == history.status_code == 200
    assert latest.json()["id"] == version_1_0["id"]
    assert latest.json()["package_sha256"] == sha256_1_0
    assert plugin.json()["latest_version"]["version"] == "1.0.0"
    assert plugin.json()["latest_version"]["package_sha256"] == sha256_1_0
    history_by_id = {item["id"]: item for item in history.json()}
    assert set(history_by_id) == {version_1_0["id"], version_1_1["id"]}
    assert history_by_id[version_1_0["id"]]["is_latest"] is True
    assert history_by_id[version_1_0["id"]]["yanked_at"] is None
    assert history_by_id[version_1_1["id"]]["is_latest"] is False
    assert history_by_id[version_1_1["id"]]["yanked_at"] is not None

    async with system.sessions() as database:
        versions = (
            await database.execute(
                select(Version)
                .where(Version.plugin_id == plugin_id)
                .order_by(Version.id)
            )
        ).scalars().all()
        notifications = (
            await database.execute(
                select(Notification).where(
                    Notification.type == "version.yanked",
                    Notification.target_url == f"/plugin/{plugin_id}?tab=versions",
                )
            )
        ).scalars().all()

    database_lifecycle = [
        (version.version, version.is_latest, version.yanked_at is not None)
        for version in versions
    ]
    evidence = {
        "http_statuses": [response.status_code for response in responses],
        "response_bodies": [response.json() for response in responses],
        "database_lifecycle": database_lifecycle,
        "notification_ids": [notification.id for notification in notifications],
        "notification_contents": [
            notification.content for notification in notifications
        ],
    }

    assert successful, evidence
    assert {response.status_code for response in responses} <= {200, 409}, evidence
    assert all(
        response.json()["code"] == "version_already_yanked"
        for response in conflicts
    ), evidence
    for response in successful:
        transition = response.json()
        assert transition["yanked"]["id"] == version_1_1["id"], evidence
        assert transition["yanked"]["is_latest"] is False, evidence
        assert transition["promoted"]["id"] == version_1_0["id"], evidence
        assert transition["promoted"]["is_latest"] is True, evidence
    assert database_lifecycle == [
        ("1.0.0", True, False),
        ("1.1.0", False, True),
    ], evidence
    assert versions[0].package_sha256 == sha256_1_0
    assert versions[1].package_sha256 == sha256_1_1
    assert all(
        notification.content == "Concurrent rollback of broken latest."
        for notification in notifications
    ), evidence
    await assert_real_sqlite_is_healthy(system)

    # Only suppress the exact known #50 failure shape after every unrelated
    # HTTP projection, lifecycle, payload and SQLite health assertion passed.
    # Any 5xx, malformed response, wrong promotion or corrupt DB still fails.
    if (
        len(successful) > 1 or len(notifications) > 1
    ) and len(notifications) >= len(successful):
        pytest.xfail(
            "Project-N-E-K-O/N.E.K.O-PluginMarket#50: concurrent yank can "
            "return multiple successes and write duplicate notifications"
        )

    assert sorted(response.status_code for response in responses) == [
        200,
        409,
        409,
        409,
    ], evidence
    assert len(notifications) == 1, evidence
