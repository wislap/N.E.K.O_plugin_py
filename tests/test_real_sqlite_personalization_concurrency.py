from __future__ import annotations

import asyncio
import traceback

import pytest
from sqlalchemy import func, select

from app.core import security as security_module
from app.models.plugin import Plugin
from app.models.plugin_like import PluginLike
from app.models.user_plugin_install import UserPluginInstall
from tests.test_real_sqlite_end_to_end import (
    DESKTOP_TOKEN,
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    create_draft,
    real_sqlite_market,
    seed_approved_plugin,
)


pytestmark = pytest.mark.asyncio


def _introspection_for_user(token: str) -> dict:
    suffix = token.removeprefix("like-user-token-")
    auth_user_id = f"auth-like-user-{suffix}"
    return {
        "active": True,
        "sub": auth_user_id,
        "scope": "openid email profile",
        "client_id": "neko-plugin-market-web-dev",
        "ext": {
            "sub": auth_user_id,
            "auth_user_id": auth_user_id,
            "identity_id": f"kratos-like-user-{suffix}",
            "email": f"like-user-{suffix}@example.test",
            "email_verified": True,
            "name": f"Concurrent Like User {suffix}",
            "preferred_username": f"concurrent-like-user-{suffix}",
        },
    }


async def test_same_user_concurrent_like_replays_converge_on_one_state(
    real_sqlite_market: RealSqliteMarket,
    caplog,
):
    """Concurrent idempotent like writes converge through the public API."""
    system = real_sqlite_market
    await create_draft(system, "concurrent_like_owner")
    plugin_id = await seed_approved_plugin(system, slug="concurrent_like_replay")

    caplog.clear()
    liked_responses = await asyncio.gather(
        *(
            system.client.put(
                f"/api/v1/plugins/{plugin_id}/like?liked=true",
                headers=authorization(),
            )
            for _ in range(8)
        )
    )

    like_statuses = [response.status_code for response in liked_responses]
    like_failures = [response for response in liked_responses if response.status_code >= 500]
    like_error_traces = [
        "".join(traceback.format_exception(*record.exc_info))
        for record in caplog.records
        if record.exc_info is not None
    ]
    liked_detail = await system.client.get(
        f"/api/v1/plugins/{plugin_id}",
        headers=authorization(),
    )
    assert liked_detail.status_code == 200, liked_detail.text
    assert liked_detail.json()["likes"] == 1
    assert liked_detail.json()["liked_by_current_user"] is True
    assert all(
        response.json()["liked"] is True
        for response in liked_responses
        if response.status_code == 200
    )

    async with system.sessions() as database:
        like_count = await database.scalar(
            select(func.count(PluginLike.id)).where(PluginLike.plugin_id == plugin_id)
        )
        stored_likes = await database.scalar(
            select(Plugin.likes).where(Plugin.id == plugin_id)
        )
    assert like_count == stored_likes == 1

    caplog.clear()
    unliked_responses = await asyncio.gather(
        *(
            system.client.put(
                f"/api/v1/plugins/{plugin_id}/like?liked=false",
                headers=authorization(),
            )
            for _ in range(8)
        )
    )

    unlike_statuses = [response.status_code for response in unliked_responses]
    unliked_detail = await system.client.get(
        f"/api/v1/plugins/{plugin_id}",
        headers=authorization(),
    )
    assert unliked_detail.status_code == 200, unliked_detail.text
    assert unliked_detail.json()["likes"] == 0
    assert unliked_detail.json()["liked_by_current_user"] is False
    assert all(
        response.json()["liked"] is False
        for response in unliked_responses
        if response.status_code == 200
    )

    async with system.sessions() as database:
        like_count = await database.scalar(
            select(func.count(PluginLike.id)).where(PluginLike.plugin_id == plugin_id)
        )
        stored_likes = await database.scalar(
            select(Plugin.likes).where(Plugin.id == plugin_id)
        )
    assert like_count == stored_likes == 0
    await assert_real_sqlite_is_healthy(system)

    assert all(status < 500 for status in unlike_statuses), [
        (response.status_code, response.text) for response in unliked_responses
    ]
    assert set(unlike_statuses) == {200}
    if like_failures:
        assert set(like_statuses) == {200, 500}, [
            (response.status_code, response.text) for response in liked_responses
        ]
        assert len(like_error_traces) == len(like_failures)
        assert all(
            "UNIQUE constraint failed: plugin_likes.plugin_id, plugin_likes.user_id"
            in trace
            and "PluginService.set_like" in trace
            for trace in like_error_traces
        ), like_error_traces
        pytest.xfail(
            "#52 concurrent idempotent like replay leaks the plugin_likes unique conflict"
        )
    assert set(like_statuses) == {200}


async def test_distinct_users_concurrent_likes_keep_public_and_durable_counts_equal(
    real_sqlite_market: RealSqliteMarket,
    monkeypatch,
):
    """Independent concurrent likes retain every user and one public count."""
    system = real_sqlite_market
    await create_draft(system, "distinct_like_owner")
    plugin_id = await seed_approved_plugin(system, slug="distinct_concurrent_likes")
    tokens = [f"like-user-token-{index}" for index in range(8)]

    async def fake_introspect(token: str) -> dict:
        if token not in tokens:
            return {"active": False}
        return _introspection_for_user(token)

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    # Establish each independent verified account through the authenticated
    # public API before exercising the like-write contention itself.
    for token in tokens:
        unliked = await system.client.put(
            f"/api/v1/plugins/{plugin_id}/like?liked=false",
            headers=authorization(token),
        )
        assert unliked.status_code == 200, unliked.text
        assert unliked.json()["liked"] is False
        assert unliked.json()["likes"] == 0

    responses = await asyncio.gather(
        *(
            system.client.put(
                f"/api/v1/plugins/{plugin_id}/like?liked=true",
                headers=authorization(token),
            )
            for token in tokens
        )
    )

    assert all(response.status_code < 500 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    assert {response.status_code for response in responses} == {200}
    public_detail = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert public_detail.status_code == 200, public_detail.text

    user_details = []
    for token in tokens:
        user_detail = await system.client.get(
            f"/api/v1/plugins/{plugin_id}",
            headers=authorization(token),
        )
        assert user_detail.status_code == 200, user_detail.text
        assert user_detail.json()["liked_by_current_user"] is True
        user_details.append(user_detail.json())

    async with system.sessions() as database:
        durable_like_count = await database.scalar(
            select(func.count(PluginLike.id)).where(PluginLike.plugin_id == plugin_id)
        )
        stored_likes = await database.scalar(
            select(Plugin.likes).where(Plugin.id == plugin_id)
        )
    public_likes = public_detail.json()["likes"]
    assert all(detail["likes"] == public_likes for detail in user_details)
    assert durable_like_count == len(tokens)
    await assert_real_sqlite_is_healthy(system)

    if public_likes != durable_like_count:
        assert stored_likes == public_likes
        assert 0 <= public_likes < durable_like_count
        pytest.xfail(
            "#53 concurrent likes from distinct users lose Plugin.likes counter updates"
        )
    assert public_likes == stored_likes == durable_like_count


async def test_distinct_users_concurrent_unlikes_keep_public_and_durable_counts_equal(
    real_sqlite_market: RealSqliteMarket,
    monkeypatch,
):
    """Independent concurrent unlikes retain no rows and a zero public count."""
    system = real_sqlite_market
    await create_draft(system, "distinct_unlike_owner")
    plugin_id = await seed_approved_plugin(system, slug="distinct_concurrent_unlikes")
    tokens = [f"like-user-token-{index}" for index in range(8)]

    async def fake_introspect(token: str) -> dict:
        if token not in tokens:
            return {"active": False}
        return _introspection_for_user(token)

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    # Establish and verify the exact durable baseline through the public API;
    # unlike contention must start from eight independent, committed likes.
    for expected_likes, token in enumerate(tokens, start=1):
        liked = await system.client.put(
            f"/api/v1/plugins/{plugin_id}/like?liked=true",
            headers=authorization(token),
        )
        assert liked.status_code == 200, liked.text
        assert liked.json()["liked"] is True
        assert liked.json()["likes"] == expected_likes

    liked_detail = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert liked_detail.status_code == 200, liked_detail.text
    assert liked_detail.json()["likes"] == len(tokens)
    for token in tokens:
        user_detail = await system.client.get(
            f"/api/v1/plugins/{plugin_id}",
            headers=authorization(token),
        )
        assert user_detail.status_code == 200, user_detail.text
        assert user_detail.json()["liked_by_current_user"] is True
        assert user_detail.json()["likes"] == len(tokens)

    async with system.sessions() as database:
        durable_like_count = await database.scalar(
            select(func.count(PluginLike.id)).where(PluginLike.plugin_id == plugin_id)
        )
        stored_likes = await database.scalar(
            select(Plugin.likes).where(Plugin.id == plugin_id)
        )
    assert durable_like_count == stored_likes == len(tokens)
    await assert_real_sqlite_is_healthy(system)

    responses = await asyncio.gather(
        *(
            system.client.put(
                f"/api/v1/plugins/{plugin_id}/like?liked=false",
                headers=authorization(token),
            )
            for token in tokens
        )
    )

    assert all(response.status_code < 500 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    assert {response.status_code for response in responses} == {200}
    assert all(response.json()["liked"] is False for response in responses)
    assert all(0 <= response.json()["likes"] < len(tokens) for response in responses)

    public_detail = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert public_detail.status_code == 200, public_detail.text
    public_likes = public_detail.json()["likes"]
    for token in tokens:
        user_detail = await system.client.get(
            f"/api/v1/plugins/{plugin_id}",
            headers=authorization(token),
        )
        assert user_detail.status_code == 200, user_detail.text
        assert user_detail.json()["liked_by_current_user"] is False
        assert user_detail.json()["likes"] == public_likes

    async with system.sessions() as database:
        durable_like_count = await database.scalar(
            select(func.count(PluginLike.id)).where(PluginLike.plugin_id == plugin_id)
        )
        stored_likes = await database.scalar(
            select(Plugin.likes).where(Plugin.id == plugin_id)
        )
    assert durable_like_count == 0
    await assert_real_sqlite_is_healthy(system)

    if public_likes != durable_like_count:
        assert stored_likes == public_likes
        assert 0 < public_likes < len(tokens)
        pytest.xfail(
            "#53 concurrent unlikes from distinct users lose Plugin.likes counter updates"
        )
    assert public_likes == stored_likes == durable_like_count


async def test_same_desktop_user_concurrent_install_upserts_keep_one_complete_snapshot(
    real_sqlite_market: RealSqliteMarket,
    caplog,
):
    """Concurrent desktop install reports converge without torn record fields."""
    system = real_sqlite_market
    await create_draft(system, "concurrent_install_owner")
    plugin_id = await seed_approved_plugin(system, slug="concurrent_install_upsert")
    payloads = [
        {
            "plugin_id": plugin_id,
            "version": f"1.{index}.0",
            "channel": "stable" if index % 2 == 0 else "beta",
            "package_sha256": format(index, "x") * 64,
            "payload_hash": f"payload-hash-{index}",
            "installed_plugin_id": f"desktop-plugin-{index}",
            "client_id": f"untrusted-client-{index}",
        }
        for index in range(8)
    ]

    caplog.clear()
    responses = await asyncio.gather(
        *(
            system.client.post(
                "/api/v1/me/installs",
                headers=authorization(DESKTOP_TOKEN),
                json=payload,
            )
            for payload in payloads
        )
    )
    response_statuses = [response.status_code for response in responses]
    install_failures = [response for response in responses if response.status_code >= 500]
    install_error_traces = [
        "".join(traceback.format_exception(*record.exc_info))
        for record in caplog.records
        if record.exc_info is not None
    ]

    listed = await system.client.get(
        "/api/v1/me/installs",
        headers=authorization(DESKTOP_TOKEN),
    )
    assert listed.status_code == 200, listed.text
    matching = [item for item in listed.json() if item["plugin_id"] == plugin_id]
    assert len(matching) == 1

    snapshot_fields = (
        "version",
        "channel",
        "package_sha256",
        "payload_hash",
        "installed_plugin_id",
    )
    submitted_snapshots = {
        tuple(payload[field] for field in snapshot_fields) for payload in payloads
    }
    public_snapshot = tuple(matching[0][field] for field in snapshot_fields)
    assert matching[0]["client_id"] == "neko-desktop"

    # NullPool must establish fresh file connections after dispose; the same
    # public projection and unique durable row must survive that boundary.
    await system.engine.dispose()
    reconnected = await system.client.get(
        "/api/v1/me/installs",
        headers=authorization(DESKTOP_TOKEN),
    )
    assert reconnected.status_code == 200, reconnected.text
    reconnected_matching = [
        item for item in reconnected.json() if item["plugin_id"] == plugin_id
    ]
    assert len(reconnected_matching) == 1
    assert tuple(
        reconnected_matching[0][field] for field in snapshot_fields
    ) == public_snapshot
    assert reconnected_matching[0]["client_id"] == "neko-desktop"

    async with system.sessions() as database:
        records = (
            await database.execute(
                select(UserPluginInstall).where(
                    UserPluginInstall.plugin_id == plugin_id
                )
            )
        ).scalars().all()
    assert len(records) == 1
    assert (
        tuple(getattr(records[0], field) for field in snapshot_fields)
        == public_snapshot
    )
    assert records[0].client_id == "neko-desktop"
    await assert_real_sqlite_is_healthy(system)

    snapshot_source_indexes = {
        field: {
            index
            for index, payload in enumerate(payloads)
            if payload[field] == public_snapshot[field_index]
        }
        for field_index, field in enumerate(snapshot_fields)
    }
    unknown_snapshot_fields = [
        field for field, indexes in snapshot_source_indexes.items() if not indexes
    ]
    assert unknown_snapshot_fields == [], {
        "public_snapshot": public_snapshot,
        "unknown_fields": unknown_snapshot_fields,
    }
    snapshot_is_torn = public_snapshot not in submitted_snapshots
    if snapshot_is_torn:
        common_source_indexes = set.intersection(*snapshot_source_indexes.values())
        assert common_source_indexes == set(), snapshot_source_indexes

    known_failures = []
    if install_failures:
        assert set(response_statuses) == {201, 500}, [
            (response.status_code, response.text) for response in responses
        ]
        assert len(install_error_traces) == len(install_failures)
        assert all(
            "UNIQUE constraint failed: user_plugin_installs.user_id, "
            "user_plugin_installs.plugin_id" in trace
            and "record_my_install" in trace
            for trace in install_error_traces
        ), install_error_traces
        known_failures.append(
            "#55 concurrent first install reports leak the unique constraint as 500"
        )
    else:
        assert set(response_statuses) == {201}

    if snapshot_is_torn:
        known_failures.append(
            "#54 concurrent install upserts can persist fields from different payloads"
        )
    if known_failures:
        pytest.xfail("; ".join(known_failures))
