from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class ReadinessResult:
    ready: bool
    checks: dict[str, str]


@lru_cache(maxsize=1)
def expected_migration_heads() -> frozenset[str]:
    repository = Path(__file__).resolve().parents[2]
    config = Config(str(repository / "alembic.ini"))
    config.set_main_option("script_location", str(repository / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    return frozenset(scripts.get_heads())


async def check_readiness(db: AsyncSession) -> ReadinessResult:
    checks = {
        "database": "unknown",
        "migrations": "unknown",
        "writable": "unknown",
    }
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        await _rollback_quietly(db)
        checks["database"] = "failed"
        return ReadinessResult(ready=False, checks=checks)

    try:
        result = await db.execute(text("SELECT version_num FROM alembic_version"))
        current_heads = frozenset(str(value) for value in result.scalars().all())
        checks["migrations"] = (
            "ok" if current_heads == expected_migration_heads() else "outdated"
        )
    except Exception:
        await _rollback_quietly(db)
        checks["migrations"] = "failed"
        return ReadinessResult(ready=False, checks=checks)

    if checks["migrations"] != "ok":
        await _rollback_quietly(db)
        return ReadinessResult(ready=False, checks=checks)

    try:
        await db.execute(
            text("UPDATE alembic_version SET version_num = version_num")
        )
        checks["writable"] = "ok"
    except Exception:
        checks["writable"] = "failed"
    if not await _rollback_quietly(db):
        checks["writable"] = "failed"
    return ReadinessResult(
        ready=checks["writable"] == "ok",
        checks=checks,
    )


async def _rollback_quietly(db: AsyncSession) -> bool:
    try:
        await db.rollback()
    except Exception:
        return False
    return True
