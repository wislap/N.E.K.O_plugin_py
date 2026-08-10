"""Reject a PostgreSQL URL that does not select one exact internal target."""
from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import unquote, urlsplit


def validate_target(
    url_file: Path, *, expected_host: str, expected_database: str
) -> None:
    target_url = url_file.read_text(encoding="utf-8").strip()
    if not target_url:
        raise SystemExit("target database URL file is empty")
    parsed = urlsplit(target_url)
    if parsed.scheme not in {"postgresql", "postgresql+asyncpg"}:
        raise SystemExit("target database URL must use PostgreSQL")
    if parsed.hostname != expected_host:
        raise SystemExit(
            f"target database host is {parsed.hostname!r}, expected {expected_host!r}"
        )
    database = unquote(parsed.path.removeprefix("/"))
    if database != expected_database:
        raise SystemExit(
            f"target database is {database!r}, expected {expected_database!r}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url-file", required=True, type=Path)
    parser.add_argument("--expected-host", required=True)
    parser.add_argument("--expected-database", required=True)
    args = parser.parse_args()
    validate_target(
        args.url_file,
        expected_host=args.expected_host,
        expected_database=args.expected_database,
    )


if __name__ == "__main__":
    main()
