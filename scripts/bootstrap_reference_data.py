"""Create the non-demo reference taxonomy required by a production database."""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.services.reference_data_service import (
    ensure_production_reference_data,
)


def _sqlite_path_from_database_url(database_url: str) -> Path:
    parsed = urlparse(database_url)
    if not parsed.scheme.startswith("sqlite") or parsed.path in {"", "/"}:
        raise SystemExit("bootstrap_reference_data.py requires a SQLite DATABASE_URL")
    path = unquote(parsed.path)
    if parsed.netloc == "" and path.startswith("//"):
        path = path[1:]
    return Path(path)


def _validate_database_paths(expected: Path, archived: Path) -> Path:
    actual = _sqlite_path_from_database_url(settings.DATABASE_URL).resolve()
    expected = expected.resolve()
    try:
        archived = archived.resolve(strict=True)
    except FileNotFoundError as exc:
        raise SystemExit(f"archived database file not found: {archived}") from exc
    if not archived.is_file():
        raise SystemExit(f"archived database is not a file: {archived}")
    if actual != expected:
        raise SystemExit(
            f"DATABASE_URL resolves to {actual}, not expected new database {expected}"
        )
    if actual == archived:
        raise SystemExit("new database path must differ from the archived database path")
    if not actual.is_file():
        raise SystemExit(f"migrated database file not found: {actual}")
    if actual.samefile(archived):
        raise SystemExit("new and archived database paths refer to the same file")
    return actual


async def run(expected: Path, archived: Path) -> None:
    actual = _validate_database_paths(expected, archived)
    async with AsyncSessionLocal() as db:
        result = await ensure_production_reference_data(db)

    await engine.dispose()
    print(
        f"production reference data ready in {actual}: "
        f"zones(created={result.created_zones}, existing={result.existing_zones})"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Safely initialize a freshly migrated production database."
    )
    parser.add_argument("--expected-database", required=True, type=Path)
    parser.add_argument("--archived-database", required=True, type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.expected_database, args.archived_database))


if __name__ == "__main__":
    main()
