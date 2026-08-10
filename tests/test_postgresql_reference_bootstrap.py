import pytest

from scripts.bootstrap_postgresql_reference_data import _validate_database


def test_postgresql_bootstrap_requires_expected_database_name():
    url = "postgresql+asyncpg://market:secret@database/neko_market"

    assert _validate_database(url, "neko_market") == "neko_market"

    with pytest.raises(SystemExit, match="not expected database"):
        _validate_database(url, "another_database")


def test_postgresql_bootstrap_rejects_sqlite():
    with pytest.raises(SystemExit, match="requires a PostgreSQL"):
        _validate_database("sqlite+aiosqlite:///market.db", "neko_market")
