from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.reference_data_service import ensure_production_reference_data


POSTGRES_TEST_DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")


@pytest.mark.skipif(
    not POSTGRES_TEST_DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is not configured",
)
def test_fresh_postgresql_database_migrates_to_application_head():
    parsed_url = make_url(POSTGRES_TEST_DATABASE_URL or "")
    assert (parsed_url.database or "").endswith("_test")

    async def reset_test_schema():
        engine = create_async_engine(POSTGRES_TEST_DATABASE_URL or "")
        try:
            async with engine.begin() as connection:
                await connection.execute(text("DROP SCHEMA public CASCADE"))
                await connection.execute(text("CREATE SCHEMA public"))
        finally:
            await engine.dispose()

    asyncio.run(reset_test_schema())

    environment = {
        **os.environ,
        "DATABASE_URL": POSTGRES_TEST_DATABASE_URL or "",
        "ENVIRONMENT": "development",
        "DEV_AUTO_CREATE_TABLES": "false",
    }

    upgraded = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr

    checked = subprocess.run(
        [sys.executable, "-m", "alembic", "check"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "No new upgrade operations detected" in checked.stdout + checked.stderr

    async def bootstrap_reference_data():
        engine = create_async_engine(POSTGRES_TEST_DATABASE_URL or "")
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with session_factory() as database:
                return await ensure_production_reference_data(database)
        finally:
            await engine.dispose()

    reference_data = asyncio.run(bootstrap_reference_data())
    assert reference_data.created_zones == 5
    assert reference_data.existing_zones == 0
