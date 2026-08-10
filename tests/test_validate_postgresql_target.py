from pathlib import Path

import pytest

from scripts.validate_postgresql_target import validate_target


def _url_file(tmp_path: Path, url: str) -> Path:
    path = tmp_path / "target-url"
    path.write_text(url, encoding="utf-8")
    return path


def test_accepts_exact_internal_rehearsal_target(tmp_path):
    validate_target(
        _url_file(
            tmp_path,
            "postgresql+asyncpg://migrator:secret@market-db:5432/"
            "neko_market_rehearsal",
        ),
        expected_host="market-db",
        expected_database="neko_market_rehearsal",
    )


@pytest.mark.parametrize(
    ("url", "message"),
    [
        (
            "postgresql+asyncpg://migrator:secret@db.example.com/"
            "neko_market_rehearsal",
            "target database host",
        ),
        (
            "postgresql+asyncpg://migrator:secret@market-db/neko_market",
            "target database is",
        ),
    ],
)
def test_rejects_target_outside_exact_rehearsal_boundary(tmp_path, url, message):
    with pytest.raises(SystemExit, match=message):
        validate_target(
            _url_file(tmp_path, url),
            expected_host="market-db",
            expected_database="neko_market_rehearsal",
        )
