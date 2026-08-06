from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core import security as security_module
from app.core.database import get_db
from app.core.time import utc_now
from app.main import app
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.routers import submissions as submissions_router
from app.services.readiness_service import expected_migration_heads
from tests.conftest import (
    TestRepositoryTargetResolver,
    build_zip_with_metadata,
)


pytestmark = pytest.mark.asyncio
REPOSITORY = Path(__file__).resolve().parents[1]
VALID_TOKEN = "real-sqlite-ory-token"
DESKTOP_TOKEN = "real-sqlite-desktop-ory-token"


@dataclass(frozen=True)
class RealSqliteMarket:
    client: AsyncClient
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]


def authorization(token: str = VALID_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def migrate_to_head(database: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPOSITORY,
        env={
            **os.environ,
            "ENVIRONMENT": "development",
            "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest_asyncio.fixture()
async def real_sqlite_market(tmp_path: Path, monkeypatch) -> AsyncIterator[RealSqliteMarket]:
    database = tmp_path / "market-e2e.sqlite3"
    migrate_to_head(database)

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database}",
        poolclass=NullPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()

    sessions = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with sessions() as database_session:
            yield database_session

    async def fake_introspect(token: str) -> dict:
        if token not in {VALID_TOKEN, DESKTOP_TOKEN}:
            return {"active": False}
        return {
            "active": True,
            "sub": "auth-user-real-sqlite",
            "scope": "openid email profile",
            "client_id": (
                "neko-desktop"
                if token == DESKTOP_TOKEN
                else "neko-plugin-market-web-dev"
            ),
            "ext": {
                "sub": "auth-user-real-sqlite",
                "auth_user_id": "auth-user-real-sqlite",
                "identity_id": "kratos-real-sqlite",
                "email": "real-sqlite@example.test",
                "email_verified": True,
                "name": "Real SQLite User",
                "preferred_username": "real-sqlite-user",
            },
        }

    async def fake_fetch_access(_auth_user_id: str | None) -> set[str]:
        return set()

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)
    monkeypatch.setattr(
        security_module.auth_authorization_service,
        "_fetch_access",
        fake_fetch_access,
    )

    original_resolver = submissions_router.service.repository_target_resolver
    original_auto_enqueue = submissions_router.service.auto_enqueue_on_submit
    submissions_router.service.repository_target_resolver = TestRepositoryTargetResolver()
    submissions_router.service.auto_enqueue_on_submit = False
    app.dependency_overrides[get_db] = override_get_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://real-sqlite.test",
        ) as client:
            yield RealSqliteMarket(client=client, engine=engine, sessions=sessions)
    finally:
        submissions_router.service.repository_target_resolver = original_resolver
        submissions_router.service.auto_enqueue_on_submit = original_auto_enqueue
        app.dependency_overrides.clear()
        await engine.dispose()


async def create_draft(system: RealSqliteMarket, slug: str) -> dict:
    response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=authorization(),
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{slug}",
            "plugin_name": f"Real SQLite {slug}",
            "plugin_slug": slug,
            "description": "End-to-end test backed by a migrated SQLite file.",
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def seed_approved_plugin(system: RealSqliteMarket, *, slug: str) -> int:
    async with system.sessions() as database:
        owner = await database.scalar(
            select(User).where(User.auth_user_id == "auth-user-real-sqlite")
        )
        assert owner is not None
        plugin = Plugin(
            name=f"Real SQLite {slug}",
            slug=slug,
            description="Approved download fixture on a migrated file database.",
            short_description="Real SQLite fixture",
            author_id=owner.id,
            author_name=owner.username,
            repo_url=f"https://github.com/neko/n.e.k.o_plugin_{slug}",
            repo_branch="main",
            tags=[],
            download_count=0,
            likes=0,
            rating_average=0,
            rating_count=0,
            status=PluginStatus.APPROVED,
            is_featured=0,
            published_at=utc_now(),
        )
        database.add(plugin)
        await database.commit()
        return plugin.id


async def assert_real_sqlite_is_healthy(system: RealSqliteMarket) -> None:
    async with system.engine.connect() as connection:
        journal_mode = await connection.scalar(text("PRAGMA journal_mode"))
        foreign_keys = await connection.scalar(text("PRAGMA foreign_keys"))
        busy_timeout = await connection.scalar(text("PRAGMA busy_timeout"))
        integrity = await connection.scalar(text("PRAGMA integrity_check"))
        foreign_key_errors = (await connection.execute(text("PRAGMA foreign_key_check"))).all()
        revisions = set(
            (await connection.execute(text("SELECT version_num FROM alembic_version"))).scalars()
        )

    assert journal_mode == "wal"
    assert foreign_keys == 1
    assert busy_timeout == 5000
    assert integrity == "ok"
    assert foreign_key_errors == []
    assert revisions == expected_migration_heads()


async def test_migrated_file_database_covers_auth_submission_and_download_flow(
    real_sqlite_market: RealSqliteMarket,
):
    system = real_sqlite_market

    rejected = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=authorization("invalid-token"),
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_rejected_auth",
            "plugin_name": "Rejected auth",
            "plugin_slug": "rejected_auth",
            "description": "Must not be persisted.",
        },
    )
    assert rejected.status_code == 401

    draft = await create_draft(system, "real_sqlite_flow")
    assert draft["status"] == "draft"

    submitted = await system.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=authorization(),
        json={"note": "Submit through the real database boundary."},
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"

    detail = await system.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=authorization(),
    )
    assert detail.status_code == 200
    assert [event["event_type"] for event in detail.json()["events"]] == [
        "draft_created",
        "submitted",
    ]

    plugin_id = await seed_approved_plugin(system, slug="real_sqlite_download")
    download = await system.client.post(f"/api/v1/plugins/{plugin_id}/download")
    plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert download.status_code == 200
    assert plugin.status_code == 200
    assert plugin.json()["download_count"] == 1

    async with system.sessions() as database:
        users = (await database.execute(select(User))).scalars().all()
    assert [(user.auth_user_id, user.username) for user in users] == [
        ("auth-user-real-sqlite", "real-sqlite-user")
    ]
    await assert_real_sqlite_is_healthy(system)


async def test_wal_busy_timeout_survives_auth_and_download_write_contention(
    real_sqlite_market: RealSqliteMarket,
):
    system = real_sqlite_market
    await create_draft(system, "real_sqlite_contention")
    plugin_id = await seed_approved_plugin(system, slug="real_sqlite_concurrent_download")

    requests = [
        system.client.post(f"/api/v1/plugins/{plugin_id}/download")
        for _ in range(16)
    ]
    requests.extend(
        system.client.get(f"/api/v1/plugins/{plugin_id}")
        for _ in range(8)
    )
    requests.extend(
        system.client.get(
            "/api/v1/review/submissions/mine",
            headers=authorization(),
        )
        for _ in range(8)
    )

    async with system.engine.connect() as lock_connection:
        await lock_connection.execute(text("BEGIN IMMEDIATE"))
        pending = asyncio.ensure_future(asyncio.gather(*requests))
        await asyncio.sleep(0.1)
        await lock_connection.commit()

    responses = await pending
    status_codes = [response.status_code for response in responses]
    assert set(status_codes) == {200}, [
        (response.status_code, response.text) for response in responses
    ]
    assert all(response.status_code < 500 for response in responses)

    plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert plugin.status_code == 200
    assert plugin.json()["download_count"] == 16
    await assert_real_sqlite_is_healthy(system)


async def test_public_version_lifecycle_keeps_channels_and_yank_recovery_independent(
    real_sqlite_market: RealSqliteMarket,
    mock_github_release,
):
    """Public projections follow stable/beta publish, yank, and recovery transitions."""
    system = real_sqlite_market
    slug = "real_sqlite_version_lifecycle"

    # Authenticate once so the canonical Auth User exists before the approved
    # plugin is attached to it. All lifecycle assertions below use HTTP APIs.
    await create_draft(system, "version_lifecycle_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)
    repository = f"n.e.k.o_plugin_{slug}"

    async def publish(version: str, channel: str, payload: bytes) -> tuple[dict, str]:
        release_url, package_sha256 = mock_github_release(
            asset_bytes=build_zip_with_metadata(payload),
            tag=f"v{version}",
            owner="neko",
            repo=repository,
            asset_name=f"{slug}.neko-plugin",
        )
        response = await system.client.post(
            f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
            headers=authorization(),
            json={"release_url": release_url, "channel": channel},
        )
        assert response.status_code == 201, response.text
        return response.json(), package_sha256

    stable_1_0, stable_1_0_sha = await publish("1.0.0", "stable", b"stable-v1")
    beta_2_0, beta_2_0_sha = await publish("2.0.0-beta.1", "beta", b"beta-v2")
    stable_1_1, _ = await publish("1.1.0", "stable", b"stable-v2")

    stable_detail = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    beta_detail = await system.client.get(
        f"/api/v1/plugins/{plugin_id}?channel=beta"
    )
    assert stable_detail.status_code == beta_detail.status_code == 200
    assert stable_detail.json()["latest_version"]["version"] == "1.1.0"
    assert beta_detail.json()["latest_version"]["version"] == "2.0.0-beta.1"
    assert beta_detail.json()["latest_version"]["channel"] == "beta"
    assert beta_detail.json()["latest_version"]["package_sha256"] == beta_2_0_sha

    yanked = await system.client.post(
        f"/api/v1/plugins/{plugin_id}/versions/{stable_1_1['id']}/yank",
        headers=authorization(),
        json={"reason": "Latest stable package is broken."},
    )
    assert yanked.status_code == 200, yanked.text
    assert yanked.json()["yanked"]["version"] == "1.1.0"
    assert yanked.json()["promoted"]["version"] == "1.0.0"

    promoted_detail = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    promoted_latest = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    unchanged_beta = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest?channel=beta"
    )
    assert promoted_detail.json()["latest_version"]["version"] == "1.0.0"
    assert promoted_detail.json()["latest_version"]["package_sha256"] == stable_1_0_sha
    assert promoted_latest.json()["id"] == stable_1_0["id"]
    assert unchanged_beta.json()["id"] == beta_2_0["id"]

    visible_versions = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions"
    )
    lifecycle_history = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    assert visible_versions.status_code == lifecycle_history.status_code == 200
    assert {item["version"] for item in visible_versions.json()} == {
        "1.0.0",
        "2.0.0-beta.1",
    }
    assert {
        item["version"] for item in lifecycle_history.json() if item["yanked_at"]
    } == {"1.1.0"}

    download = await system.client.post(f"/api/v1/plugins/{plugin_id}/download")
    after_download = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert download.status_code == 200
    assert after_download.json()["download_count"] == 1
    assert (
        after_download.json()["latest_version"]["package_url"]
        == stable_1_0["package_url"]
    )

    stable_1_2, stable_1_2_sha = await publish("1.2.0", "stable", b"stable-v3")
    recovered_detail = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    recovered_latest = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    assert recovered_detail.json()["latest_version"]["version"] == "1.2.0"
    assert recovered_detail.json()["latest_version"]["package_sha256"] == stable_1_2_sha
    assert recovered_latest.json()["id"] == stable_1_2["id"]
    latest_beta_after_recovery = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest?channel=beta"
    )
    assert latest_beta_after_recovery.json()["id"] == beta_2_0["id"]

    yanked_old_stable = await system.client.post(
        f"/api/v1/plugins/{plugin_id}/versions/{stable_1_0['id']}/yank",
        headers=authorization(),
        json={"reason": "Retire the old stable after recovery."},
    )
    latest_after_old_yank = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    assert yanked_old_stable.status_code == 200
    assert yanked_old_stable.json()["promoted"] is None
    assert latest_after_old_yank.json()["id"] == stable_1_2["id"]
    await assert_real_sqlite_is_healthy(system)
