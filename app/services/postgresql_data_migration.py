from __future__ import annotations

import base64
import enum
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import Table, and_, bindparam, func, inspect, or_, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.database import Base
import app.models  # noqa: F401
from app.services.readiness_service import expected_migration_heads


_DEFERRED_FOREIGN_KEYS: dict[str, tuple[str, ...]] = {
    "permission_groups": ("parent_id",),
    "plugin_submissions": (
        "current_snapshot_id",
        "current_review_case_id",
    ),
}


@dataclass(frozen=True)
class TableMigrationReport:
    name: str
    source_rows: int
    target_rows: int
    source_digest: str
    target_digest: str

    @property
    def matches(self) -> bool:
        return (
            self.source_rows == self.target_rows
            and self.source_digest == self.target_digest
        )


@dataclass(frozen=True)
class DataMigrationReport:
    claim: str
    source_database: str
    target_database: str
    total_rows: int
    tables: tuple[TableMigrationReport, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        for table, table_payload in zip(self.tables, payload["tables"], strict=True):
            table_payload["matches"] = table.matches
        return payload


async def migrate_sqlite_to_postgresql(
    *,
    source_database_url: str,
    target_database_url: str,
    expected_target_database: str,
    writers_stopped: bool,
    batch_size: int = 500,
) -> DataMigrationReport:
    """Copy a frozen SQLite database into an empty migrated PostgreSQL schema."""
    source_url = make_url(source_database_url)
    target_url = make_url(target_database_url)
    if source_url.get_backend_name() != "sqlite":
        raise RuntimeError("source database must use SQLite")
    if target_url.get_backend_name() != "postgresql":
        raise RuntimeError("target database must use PostgreSQL")
    if (target_url.database or "") != expected_target_database:
        raise RuntimeError(
            f"target URL selects {target_url.database!r}, not expected database "
            f"{expected_target_database!r}"
        )
    if not writers_stopped:
        raise RuntimeError("refusing migration without confirmed stopped writers")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")

    source_engine = create_async_engine(source_database_url, poolclass=NullPool)
    target_engine = create_async_engine(target_database_url, poolclass=NullPool)
    source_connection = await source_engine.connect()
    try:
        # BEGIN IMMEDIATE gives the copy one stable snapshot and prevents a
        # forgotten SQLite writer from changing it after the safety check.
        await source_connection.exec_driver_sql("BEGIN IMMEDIATE")
        await _validate_sqlite_source(source_connection)
        try:
            async with target_engine.begin() as target_connection:
                await target_connection.execute(
                    text(
                        "SELECT pg_advisory_xact_lock("
                        "hashtext('neko_market_sqlite_to_postgresql'))"
                    )
                )
                await _validate_schema(target_connection, dialect="postgresql")
                target_row_counts = await _target_row_counts(target_connection)
                if any(target_row_counts.values()):
                    reports = await _compare_all_tables(
                        source_connection, target_connection
                    )
                    claim = "reused"
                else:
                    await _copy_all_tables(
                        source_connection,
                        target_connection,
                        batch_size=batch_size,
                    )
                    await _restore_deferred_foreign_keys(
                        source_connection,
                        target_connection,
                        batch_size=batch_size,
                    )
                    reports = await _compare_all_tables(
                        source_connection, target_connection
                    )
                    claim = "copied"
                mismatches = [report.name for report in reports if not report.matches]
                if mismatches:
                    context = (
                        "non-empty target does not match source"
                        if claim == "reused"
                        else "post-copy validation mismatch"
                    )
                    raise RuntimeError(
                        context + ": " + ", ".join(mismatches)
                    )
                await _synchronize_postgresql_sequences(target_connection)
        finally:
            await source_connection.rollback()
    finally:
        await source_connection.close()
        await source_engine.dispose()
        await target_engine.dispose()

    return DataMigrationReport(
        claim=claim,
        source_database=source_url.database or "",
        target_database=target_url.database or "",
        total_rows=sum(report.source_rows for report in reports),
        tables=tuple(reports),
    )


async def _validate_sqlite_source(connection: AsyncConnection) -> None:
    await _validate_schema(connection, dialect="sqlite")
    integrity = await connection.scalar(text("PRAGMA integrity_check"))
    if integrity != "ok":
        raise RuntimeError(f"SQLite integrity check failed: {integrity}")
    foreign_key_rows = (
        await connection.execute(text("PRAGMA foreign_key_check"))
    ).all()
    if foreign_key_rows:
        raise RuntimeError(
            f"SQLite foreign key check found {len(foreign_key_rows)} violation(s)"
        )


async def _validate_schema(
    connection: AsyncConnection, *, dialect: str
) -> None:
    actual_dialect = connection.dialect.name
    if actual_dialect != dialect:
        raise RuntimeError(
            f"expected {dialect} connection, received {actual_dialect}"
        )
    current_heads = frozenset(
        str(value)
        for value in (
            await connection.execute(text("SELECT version_num FROM alembic_version"))
        ).scalars()
    )
    if current_heads != expected_migration_heads():
        raise RuntimeError(
            "database migration head mismatch: "
            f"current={sorted(current_heads)}, "
            f"expected={sorted(expected_migration_heads())}"
        )

    table_names = await connection.run_sync(
        lambda sync_connection: set(inspect(sync_connection).get_table_names())
    )
    table_names = {
        name for name in table_names if not name.startswith("sqlite_")
    }
    expected_tables = set(Base.metadata.tables) | {"alembic_version"}
    if table_names != expected_tables:
        missing = sorted(expected_tables - table_names)
        unexpected = sorted(table_names - expected_tables)
        raise RuntimeError(
            f"database table set mismatch: missing={missing}, unexpected={unexpected}"
        )


async def _target_row_counts(connection: AsyncConnection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        count = int(
            await connection.scalar(select(func.count()).select_from(table)) or 0
        )
        counts[table.name] = count
    return counts


async def _copy_all_tables(
    source: AsyncConnection,
    target: AsyncConnection,
    *,
    batch_size: int,
) -> None:
    for table in Base.metadata.sorted_tables:
        primary_keys = tuple(table.primary_key.columns)
        if not primary_keys:
            raise RuntimeError(f"table has no primary key: {table.name}")
        statement = select(table).order_by(*primary_keys)
        result = await source.stream(statement)
        async for partition in result.mappings().partitions(batch_size):
            rows: list[dict[str, Any]] = []
            for source_row in partition:
                row = dict(source_row)
                row.update(
                    {
                        column_name: None
                        for column_name in _DEFERRED_FOREIGN_KEYS.get(table.name, ())
                    }
                )
                rows.append(row)
            if rows:
                await target.execute(table.insert(), rows)


async def _restore_deferred_foreign_keys(
    source: AsyncConnection,
    target: AsyncConnection,
    *,
    batch_size: int,
) -> None:
    for table_name, deferred_column_names in _DEFERRED_FOREIGN_KEYS.items():
        table = Base.metadata.tables[table_name]
        primary_keys = tuple(table.primary_key.columns)
        preserved_columns = tuple(
            column for column in table.columns if column.onupdate is not None
        )
        value_columns = (
            tuple(table.c[name] for name in deferred_column_names)
            + preserved_columns
        )
        result = await source.stream(
            select(*primary_keys, *value_columns)
            .where(
                or_(
                    *(table.c[name].is_not(None) for name in deferred_column_names)
                )
            )
            .order_by(*primary_keys)
        )
        statement = update(table).where(
            and_(
                *(
                    column == bindparam(f"_migration_pk_{column.name}")
                    for column in primary_keys
                )
            )
        ).values(
            {
                column.name: bindparam(f"_migration_value_{column.name}")
                for column in value_columns
            }
        )
        async for partition in result.mappings().partitions(batch_size):
            parameters = [
                {
                    **{
                        f"_migration_pk_{column.name}": row[column.name]
                        for column in primary_keys
                    },
                    **{
                        f"_migration_value_{column.name}": row[column.name]
                        for column in value_columns
                    },
                }
                for row in partition
            ]
            if parameters:
                await target.execute(statement, parameters)


async def _compare_all_tables(
    source: AsyncConnection,
    target: AsyncConnection,
) -> list[TableMigrationReport]:
    reports: list[TableMigrationReport] = []
    for table in Base.metadata.sorted_tables:
        source_rows, source_digest = await _table_digest(source, table)
        target_rows, target_digest = await _table_digest(target, table)
        reports.append(
            TableMigrationReport(
                name=table.name,
                source_rows=source_rows,
                target_rows=target_rows,
                source_digest=source_digest,
                target_digest=target_digest,
            )
        )
    return reports


async def _table_digest(
    connection: AsyncConnection, table: Table
) -> tuple[int, str]:
    primary_keys = tuple(table.primary_key.columns)
    result = await connection.stream(select(table).order_by(*primary_keys))
    digest = hashlib.sha256()
    row_count = 0
    async for row in result.mappings():
        canonical_row = [_canonical_value(row[column.name]) for column in table.columns]
        digest.update(
            json.dumps(
                canonical_row,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        )
        digest.update(b"\n")
        row_count += 1
    return row_count, digest.hexdigest()


def _canonical_value(value: Any) -> Any:
    if isinstance(value, enum.Enum):
        return value.value
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return {"$bytes": base64.b64encode(value).decode("ascii")}
    if isinstance(value, float):
        return {"$float": value.hex()}
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    raise TypeError(f"unsupported digest value type: {type(value).__name__}")


async def _synchronize_postgresql_sequences(connection: AsyncConnection) -> None:
    for table in Base.metadata.sorted_tables:
        primary_keys = tuple(table.primary_key.columns)
        if len(primary_keys) != 1:
            continue
        primary_key = primary_keys[0]
        try:
            if primary_key.type.python_type is not int:
                continue
        except NotImplementedError:
            continue
        sequence_name = await connection.scalar(
            text("SELECT pg_get_serial_sequence(:table_name, :column_name)"),
            {"table_name": table.name, "column_name": primary_key.name},
        )
        if not sequence_name:
            continue
        maximum = await connection.scalar(select(func.max(primary_key)))
        await connection.execute(
            text(
                "SELECT setval(CAST(:sequence_name AS regclass), "
                ":sequence_value, :is_called)"
            ),
            {
                "sequence_name": sequence_name,
                "sequence_value": int(maximum) if maximum is not None else 1,
                "is_called": maximum is not None,
            },
        )
