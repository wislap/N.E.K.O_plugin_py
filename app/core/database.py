from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool
import time
import logging

from app.core.config import settings

logger = logging.getLogger(__name__)

def create_database_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 5,
) -> AsyncEngine:
    """Create the supported database adapter with bounded pooling semantics."""
    backend_name = make_url(database_url).get_backend_name()
    if backend_name == "sqlite":
        return create_async_engine(
            database_url,
            echo=False,
            poolclass=NullPool,
        )
    if backend_name == "postgresql":
        return create_async_engine(
            database_url,
            echo=False,
            pool_pre_ping=True,
            pool_size=pool_size,
            max_overflow=max_overflow,
        )
    raise RuntimeError(f"unsupported database backend: {backend_name}")


engine = create_database_engine(
    settings.DATABASE_URL,
    pool_size=settings.DATABASE_POOL_SIZE,
    max_overflow=settings.DATABASE_MAX_OVERFLOW,
)


# Slow query monitoring
@event.listens_for(Engine, "before_cursor_execute")
def _receive_before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    """Record query start time."""
    context._query_start_time = time.time()


@event.listens_for(Engine, "after_cursor_execute")
def _receive_after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    """Log slow queries (> 1 second)."""
    elapsed = time.time() - context._query_start_time
    if elapsed > 1.0:
        # Truncate statement for logging
        statement_preview = statement[:500] if len(statement) > 500 else statement
        logger.warning(
            f"Slow query detected ({elapsed:.2f}s): {statement_preview}"
        )


if make_url(settings.DATABASE_URL).get_backend_name() == "sqlite":
    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            # WAL initialization can need a write lock when several processes
            # open a fresh database together. Install the busy handler before
            # any PRAGMA that may contend so worker startup waits instead of
            # crashing with SQLITE_BUSY.
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()

# 异步会话工厂
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# 声明基类
Base = declarative_base()


def _ensure_development_columns(sync_connection) -> None:
    """补齐开发库中 create_all 不会自动新增的已知列。"""
    if sync_connection.dialect.name != "sqlite":
        return
    inspector = inspect(sync_connection)
    if "users" not in inspector.get_table_names():
        return

    user_columns = {
        column["name"] for column in inspector.get_columns("users")
    }
    if "deleted_at" not in user_columns:
        sync_connection.execute(text("ALTER TABLE users ADD COLUMN deleted_at DATETIME"))
    if "auth_user_id" not in user_columns:
        sync_connection.execute(text("ALTER TABLE users ADD COLUMN auth_user_id VARCHAR(255)"))
        sync_connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_auth_user_id ON users (auth_user_id)"))
    if "ory_subject" not in user_columns:
        sync_connection.execute(text("ALTER TABLE users ADD COLUMN ory_subject VARCHAR(255)"))
        sync_connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_ory_subject ON users (ory_subject)"))


async def ensure_development_schema() -> None:
    """开发环境自动建表，并补齐旧本地库缺失的轻量 schema 变更。"""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_development_columns)


async def get_db():
    """获取数据库会话的依赖函数"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
