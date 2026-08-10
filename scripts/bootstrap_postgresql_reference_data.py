"""Safely initialize required reference data in a fresh PostgreSQL database."""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.services.reference_data_service import ensure_production_reference_data


def _validate_database(database_url: str, expected_database: str) -> str:
    parsed_url = make_url(database_url)
    if parsed_url.get_backend_name() != "postgresql":
        raise SystemExit(
            "bootstrap_postgresql_reference_data.py requires a PostgreSQL DATABASE_URL"
        )
    actual_database = parsed_url.database or ""
    if actual_database != expected_database:
        raise SystemExit(
            f"DATABASE_URL targets {actual_database!r}, not expected database "
            f"{expected_database!r}"
        )
    return actual_database


async def run(expected_database: str) -> None:
    actual_database = _validate_database(settings.DATABASE_URL, expected_database)
    async with AsyncSessionLocal() as database:
        result = await ensure_production_reference_data(database)
    await engine.dispose()
    print(
        f"production reference data ready in PostgreSQL database {actual_database}: "
        f"zones(created={result.created_zones}, existing={result.existing_zones})"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Safely initialize a freshly migrated PostgreSQL database."
    )
    parser.add_argument("--expected-database", required=True)
    args = parser.parse_args()
    asyncio.run(run(args.expected_database))


if __name__ == "__main__":
    main()
