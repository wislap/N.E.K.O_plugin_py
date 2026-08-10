from __future__ import annotations

from sqlalchemy import Table
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Insert


def conflict_insert(db: AsyncSession, table: type | Table) -> Insert:
    """Return the supported dialect's INSERT ... ON CONFLICT adapter."""
    dialect_name = db.get_bind().dialect.name
    if dialect_name == "sqlite":
        return sqlite_insert(table)
    if dialect_name == "postgresql":
        return postgresql_insert(table)
    raise RuntimeError(f"unsupported database dialect: {dialect_name}")
