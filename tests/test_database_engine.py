from sqlalchemy.pool import NullPool
from sqlalchemy.pool.impl import AsyncAdaptedQueuePool

from app.core.database import create_database_engine


def test_sqlite_engine_remains_unpooled():
    engine = create_database_engine("sqlite+aiosqlite:///:memory:")

    assert isinstance(engine.pool, NullPool)


def test_postgresql_engine_uses_bounded_pre_ping_pool():
    engine = create_database_engine(
        "postgresql+asyncpg://market:secret@database/neko_market",
        pool_size=3,
        max_overflow=4,
    )

    assert isinstance(engine.pool, AsyncAdaptedQueuePool)
    assert engine.pool.size() == 3
    assert engine.pool._max_overflow == 4
    assert engine.pool._pre_ping is True
