from app.core.config import Settings


def test_database_url_can_be_loaded_from_a_mounted_secret(tmp_path):
    secret = tmp_path / "database-url"
    secret.write_text(
        "postgresql+asyncpg://market_app:secret@market-db:5432/neko_market\n",
        encoding="utf-8",
    )

    configured = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        DATABASE_URL="sqlite+aiosqlite:///ignored.db",
        DATABASE_URL_FILE=str(secret),
    )

    assert configured.DATABASE_URL == (
        "postgresql+asyncpg://market_app:secret@market-db:5432/neko_market"
    )


def test_database_url_secret_must_not_be_empty(tmp_path):
    secret = tmp_path / "database-url"
    secret.write_text("\n", encoding="utf-8")

    try:
        Settings(
            _env_file=None,
            ENVIRONMENT="development",
            DATABASE_URL_FILE=str(secret),
        )
    except ValueError as error:
        assert "DATABASE_URL_FILE" in str(error)
    else:
        raise AssertionError("empty database URL secret was accepted")
