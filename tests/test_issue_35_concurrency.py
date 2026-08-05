from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
import pytest_asyncio
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.database import Base, get_db
from app.core.security import (
    get_current_desktop_user,
    get_current_user,
    get_current_user_optional,
    security,
)
from app.core.time import utc_now
from app.main import app
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.routers import submissions as submissions_router
from tests.conftest import TestRepositoryTargetResolver


pytestmark = pytest.mark.asyncio


@dataclass(frozen=True)
class ConcurrentMarket:
    client: AsyncClient
    plugin_id: int


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer issue-35-token:{username}"}


async def create_draft(system: ConcurrentMarket, slug: str) -> dict:
    response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth("issue35-owner"),
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{slug}",
            "plugin_name": f"Issue 35 {slug}",
            "plugin_slug": slug,
            "description": "Initial issue 35 concurrency fixture.",
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
        },
    )
    assert response.status_code == 201
    return response.json()


@pytest_asyncio.fixture()
async def concurrent_market(tmp_path) -> AsyncIterator[ConcurrentMarket]:
    database_path = tmp_path / "issue-35.sqlite3"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database_path}",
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

    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    now = utc_now()
    owner = User(
        username="issue35-owner",
        email="issue35-owner@example.test",
        auth_user_id="issue35-owner-auth",
        ory_subject="issue35-owner-ory",
        is_active=True,
        email_verified_at=now,
    )
    reviewer = User(
        username="issue35-reviewer",
        email="issue35-reviewer@example.test",
        auth_user_id="issue35-reviewer-auth",
        ory_subject="issue35-reviewer-ory",
        is_active=True,
        email_verified_at=now,
    )
    async with session_factory() as database:
        database.add_all([owner, reviewer])
        await database.flush()
        plugin = Plugin(
            name="Atomic Download Counter",
            slug="atomic_download_counter",
            description="Issue 35 download counter fixture.",
            short_description="Counter fixture",
            author_id=owner.id,
            author_name=owner.username,
            repo_url="https://github.com/neko/n.e.k.o_plugin_atomic_download_counter",
            repo_branch="main",
            tags=[],
            download_count=0,
            likes=0,
            rating_average=0,
            rating_count=0,
            status=PluginStatus.APPROVED,
            is_featured=0,
            published_at=now,
        )
        database.add(plugin)
        await database.commit()
        plugin_id = plugin.id

    permissions = {"issue35-reviewer": {"plugin:review"}}

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as database:
            yield database

    async def override_current_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
        database: AsyncSession = Depends(override_get_db),
    ) -> User:
        if credentials is None or not credentials.credentials.startswith(
            "issue-35-token:"
        ):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        username = credentials.credentials.removeprefix("issue-35-token:")
        user = await database.scalar(
            select(User).where(User.username == username, User.deleted_at.is_(None))
        )
        if user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        user.set_authorization_access(permissions=permissions.get(username, set()))
        return user

    async def override_current_user_optional(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
        database: AsyncSession = Depends(override_get_db),
    ) -> User | None:
        if credentials is None:
            return None
        return await override_current_user(credentials, database)

    original_resolver = submissions_router.service.repository_target_resolver
    original_auto_enqueue = submissions_router.service.auto_enqueue_on_submit
    submissions_router.service.repository_target_resolver = TestRepositoryTargetResolver()
    submissions_router.service.auto_enqueue_on_submit = False
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_current_user
    app.dependency_overrides[get_current_desktop_user] = override_current_user
    app.dependency_overrides[get_current_user_optional] = override_current_user_optional

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://issue-35.test",
        ) as client:
            yield ConcurrentMarket(client=client, plugin_id=plugin_id)
    finally:
        submissions_router.service.repository_target_resolver = original_resolver
        submissions_router.service.auto_enqueue_on_submit = original_auto_enqueue
        app.dependency_overrides.clear()
        await engine.dispose()


async def test_concurrent_downloads_are_counted_exactly_once(
    concurrent_market: ConcurrentMarket,
):
    count = 32
    responses = await asyncio.gather(
        *(
            concurrent_market.client.post(
                f"/api/v1/plugins/{concurrent_market.plugin_id}/download"
            )
            for _ in range(count)
        )
    )

    assert {response.status_code for response in responses} == {200}
    detail = await concurrent_market.client.get(
        f"/api/v1/plugins/{concurrent_market.plugin_id}"
    )
    assert detail.status_code == 200
    assert detail.json()["download_count"] == count


async def test_concurrent_submit_records_one_state_transition(
    concurrent_market: ConcurrentMarket,
):
    draft = await create_draft(concurrent_market, "submit_once")
    responses = await asyncio.gather(
        *(
            concurrent_market.client.post(
                f"/api/v1/review/submissions/{draft['id']}/submit",
                headers=auth("issue35-owner"),
                json={"note": "Concurrent submit."},
            )
            for _ in range(2)
        )
    )

    status_codes = [response.status_code for response in responses]
    assert sorted(status_codes) == [200, 409]
    detail = await concurrent_market.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth("issue35-owner"),
    )
    assert detail.status_code == 200
    submitted_events = [
        event for event in detail.json()["events"] if event["event_type"] == "submitted"
    ]
    assert len(submitted_events) == 1

    duplicate_submit = await concurrent_market.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth("issue35-owner"),
        json={"note": "Stale duplicate submit."},
    )
    stale_draft_update = await concurrent_market.client.put(
        f"/api/v1/review/submissions/{draft['id']}/draft",
        headers=auth("issue35-owner"),
        json={"description": "This update arrived after submit."},
    )
    assert duplicate_submit.status_code == 409
    assert stale_draft_update.status_code == 409


async def test_concurrent_draft_updates_and_submit_return_conflicts_not_500(
    concurrent_market: ConcurrentMarket,
):
    draft = await create_draft(concurrent_market, "draft_submit_race")
    requests = [
        concurrent_market.client.put(
            f"/api/v1/review/submissions/{draft['id']}/draft",
            headers=auth("issue35-owner"),
            json={"description": f"Concurrent description {index}."},
        )
        for index in range(8)
    ]
    requests.append(
        concurrent_market.client.post(
            f"/api/v1/review/submissions/{draft['id']}/submit",
            headers=auth("issue35-owner"),
            json={"note": "Concurrent submit."},
        )
    )

    responses = await asyncio.gather(*requests)
    status_codes = [response.status_code for response in responses]
    assert all(code in {200, 409} for code in status_codes), status_codes
    assert 200 in status_codes

    detail = await concurrent_market.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth("issue35-owner"),
    )
    assert detail.status_code == 200
    body = detail.json()
    revision_numbers = [snapshot["revision_number"] for snapshot in body["snapshots"]]
    assert revision_numbers == list(range(1, len(revision_numbers) + 1))
    assert body["current_snapshot_id"] == body["snapshots"][-1]["id"]
    assert body["status"] in {"draft", "submitted"}


async def test_reject_and_revision_have_exactly_one_winner(
    concurrent_market: ConcurrentMarket,
):
    draft = await create_draft(concurrent_market, "reject_revision_race")
    submitted_response = await concurrent_market.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth("issue35-owner"),
        json={"note": "Ready for review."},
    )
    assert submitted_response.status_code == 200
    submitted = submitted_response.json()
    started_response = await concurrent_market.client.post(
        f"/api/v1/admin/review/submissions/{draft['id']}/start",
        headers=auth("issue35-reviewer"),
        json={"note": "Start concurrent review."},
    )
    assert started_response.status_code == 200
    case_id = started_response.json()["current_review_case_id"]

    revision, rejection = await asyncio.gather(
        concurrent_market.client.post(
            f"/api/v1/review/submissions/{draft['id']}/revision",
            headers=auth("issue35-owner"),
            json={
                "base_snapshot_id": submitted["current_snapshot_id"],
                "note": "Author revision races reviewer rejection.",
                "description": "Revised description.",
            },
        ),
        concurrent_market.client.post(
            f"/api/v1/admin/review/cases/{case_id}/reject",
            headers=auth("issue35-reviewer"),
            json={"summary": "Reviewer rejection races author revision."},
        ),
    )

    assert sorted([revision.status_code, rejection.status_code]) == [200, 409]
    detail = await concurrent_market.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth("issue35-owner"),
    )
    assert detail.status_code == 200
    body = detail.json()
    if revision.status_code == 200:
        assert body["status"] == "submitted"
        assert body["decision"] is None
        assert body["current_review_case_id"] is None
        assert len(body["snapshots"]) == 2
        stale_rejection = await concurrent_market.client.post(
            f"/api/v1/admin/review/cases/{case_id}/reject",
            headers=auth("issue35-reviewer"),
            json={"summary": "Stale rejection retry."},
        )
        assert stale_rejection.status_code == 409
    else:
        assert body["status"] == "closed"
        assert body["decision"] == "rejected"
        assert len(body["snapshots"]) == 1
        stale_revision = await concurrent_market.client.post(
            f"/api/v1/review/submissions/{draft['id']}/revision",
            headers=auth("issue35-owner"),
            json={
                "base_snapshot_id": submitted["current_snapshot_id"],
                "note": "Retry after reviewer rejection.",
                "description": "Stale revision retry.",
            },
        )
        assert stale_revision.status_code == 409


async def test_reject_wins_before_a_valid_revision_attempt(
    concurrent_market: ConcurrentMarket,
):
    draft = await create_draft(concurrent_market, "reject_wins")
    submitted_response = await concurrent_market.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth("issue35-owner"),
        json={"note": "Ready for deterministic review race."},
    )
    assert submitted_response.status_code == 200
    submitted = submitted_response.json()
    started_response = await concurrent_market.client.post(
        f"/api/v1/admin/review/submissions/{draft['id']}/start",
        headers=auth("issue35-reviewer"),
        json={"note": "Start deterministic review race."},
    )
    assert started_response.status_code == 200
    case_id = started_response.json()["current_review_case_id"]
    rejection_finished = asyncio.Event()

    async def reject_first():
        try:
            return await concurrent_market.client.post(
                f"/api/v1/admin/review/cases/{case_id}/reject",
                headers=auth("issue35-reviewer"),
                json={"summary": "Reviewer wins this scheduled interleaving."},
            )
        finally:
            rejection_finished.set()

    async def revise_after_rejection():
        await rejection_finished.wait()
        return await concurrent_market.client.post(
            f"/api/v1/review/submissions/{draft['id']}/revision",
            headers=auth("issue35-owner"),
            json={
                "base_snapshot_id": submitted["current_snapshot_id"],
                "note": "Valid stale revision after rejection.",
                "description": "This revision must lose with a conflict.",
            },
        )

    rejection, revision = await asyncio.gather(
        reject_first(),
        revise_after_rejection(),
    )

    assert rejection.status_code == 200
    assert revision.status_code == 409
    detail = await concurrent_market.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth("issue35-owner"),
    )
    assert detail.status_code == 200
    assert detail.json()["status"] == "closed"
    assert detail.json()["decision"] == "rejected"
    assert len(detail.json()["snapshots"]) == 1
