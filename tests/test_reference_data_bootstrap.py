from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.category import Category
from app.models.zone import Zone
from app.services.reference_data_service import (
    PRODUCTION_ZONES,
    ensure_production_reference_data,
)
from scripts.bootstrap_reference_data import _validate_database_paths


@pytest.mark.asyncio
async def test_bootstrap_creates_reference_data_and_is_idempotent(db_session):
    first = await ensure_production_reference_data(db_session)
    second = await ensure_production_reference_data(db_session)

    assert first.created_zones == len(PRODUCTION_ZONES)
    assert second.created_zones == 0
    assert second.existing_zones == len(PRODUCTION_ZONES)
    assert await db_session.scalar(select(func.count()).select_from(Zone)) == len(
        PRODUCTION_ZONES
    )
    assert await db_session.scalar(select(func.count()).select_from(Category)) == 0


@pytest.mark.asyncio
async def test_bootstrap_does_not_overwrite_operator_changes(db_session):
    await ensure_production_reference_data(db_session)
    zone = await db_session.scalar(select(Zone).where(Zone.slug == "game"))
    assert zone is not None
    zone.description = "运营修改后的说明"
    await db_session.commit()

    result = await ensure_production_reference_data(db_session)
    await db_session.refresh(zone)

    assert result.created_zones == 0
    assert zone.description == "运营修改后的说明"


@pytest.mark.asyncio
async def test_bootstrap_refuses_unknown_zones(db_session):
    db_session.add(Zone(name="游戏区", slug="games", sort_order=99))
    await db_session.commit()

    with pytest.raises(RuntimeError, match="unknown zones"):
        await ensure_production_reference_data(db_session)

    await db_session.rollback()
    assert await db_session.scalar(select(func.count()).select_from(Category)) == 0


@pytest.mark.asyncio
async def test_bootstrap_refuses_a_database_with_business_data(db_session):
    db_session.add(Category(name="existing", slug="existing"))
    await db_session.commit()

    with pytest.raises(RuntimeError, match="non-reference data"):
        await ensure_production_reference_data(db_session)

    await db_session.rollback()
    assert await db_session.scalar(select(func.count()).select_from(Zone)) == 0


def test_bootstrap_requires_the_archived_database_file(tmp_path, monkeypatch):
    new_database = tmp_path / "new.db"
    new_database.touch()
    monkeypatch.setattr(
        "scripts.bootstrap_reference_data.settings.DATABASE_URL",
        f"sqlite+aiosqlite:///{new_database}",
    )

    with pytest.raises(SystemExit, match="archived database file not found"):
        _validate_database_paths(new_database, tmp_path / "missing-old.db")


def test_bootstrap_accepts_distinct_existing_database_files(tmp_path, monkeypatch):
    new_database = tmp_path / "new.db"
    archived_database = tmp_path / "old.db"
    new_database.touch()
    archived_database.touch()
    monkeypatch.setattr(
        "scripts.bootstrap_reference_data.settings.DATABASE_URL",
        f"sqlite+aiosqlite:///{new_database}",
    )

    assert (
        _validate_database_paths(new_database, archived_database)
        == new_database.resolve()
    )
