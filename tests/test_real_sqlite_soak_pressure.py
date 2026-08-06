from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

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


async def test_repeated_mixed_api_waves_recover_after_sqlite_write_contention(
    real_sqlite_market: RealSqliteMarket,
):
    """Mixed public API traffic stays exact across repeated WAL lock/release cycles."""
    system = real_sqlite_market
    wave_count = 6
    downloads_per_wave = 6
    drafts = [
        await create_draft(system, f"mixed_pressure_{wave}")
        for wave in range(wave_count)
    ]
    plugin_id = await seed_approved_plugin(system, slug="mixed_pressure_download")

    for wave, draft in enumerate(drafts, start=1):
        version = f"1.{wave}.0"
        requests = [
            system.client.post(f"/api/v1/plugins/{plugin_id}/download")
            for _ in range(downloads_per_wave)
        ]
        requests.extend(
            system.client.get(f"/api/v1/plugins/{plugin_id}")
            for _ in range(3)
        )
        requests.extend(
            system.client.get(
                "/api/v1/review/submissions/mine?page_size=100",
                headers=authorization(),
            )
            for _ in range(2)
        )
        requests.extend(
            [
                system.client.post(
                    f"/api/v1/review/submissions/{draft['id']}/submit",
                    headers=authorization(),
                    json={"note": f"Mixed pressure wave {wave}."},
                ),
                system.client.post(
                    "/api/v1/me/installs",
                    headers=authorization(DESKTOP_TOKEN),
                    json={
                        "plugin_id": plugin_id,
                        "version": version,
                        "channel": "stable",
                        "package_sha256": f"{wave:x}" * 64,
                    },
                ),
            ]
        )

        async with system.engine.connect() as lock_connection:
            await lock_connection.execute(text("BEGIN IMMEDIATE"))
            pending = asyncio.ensure_future(asyncio.gather(*requests))
            await asyncio.sleep(0.05)
            assert not pending.done(), "write traffic must wait for the held SQLite lock"
            await lock_connection.commit()

        responses = await pending
        expected_statuses = [200] * (downloads_per_wave + 3 + 2 + 1) + [201]
        assert [response.status_code for response in responses] == expected_statuses, [
            (response.status_code, response.text) for response in responses
        ]

        plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
        assert plugin.status_code == 200
        assert plugin.json()["download_count"] == wave * downloads_per_wave

        submission = await system.client.get(
            f"/api/v1/review/submissions/{draft['id']}",
            headers=authorization(),
        )
        assert submission.status_code == 200
        assert submission.json()["status"] == "submitted"
        assert [event["event_type"] for event in submission.json()["events"]] == [
            "draft_created",
            "submitted",
        ]

        installs = await system.client.get(
            "/api/v1/me/installs",
            headers=authorization(),
        )
        assert installs.status_code == 200
        assert [
            (record["plugin_id"], record["version"], record["channel"])
            for record in installs.json()
        ] == [(plugin_id, version, "stable")]

    submissions = await system.client.get(
        "/api/v1/review/submissions/mine?page_size=100",
        headers=authorization(),
    )
    assert submissions.status_code == 200
    body = submissions.json()
    assert body["total"] == wave_count
    assert {item["id"] for item in body["items"]} == {
        draft["id"] for draft in drafts
    }
    assert {item["status"] for item in body["items"]} == {"submitted"}
    await assert_real_sqlite_is_healthy(system)
