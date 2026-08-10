from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
from pathlib import Path

import pytest

from scripts.migrate_sqlite_to_postgresql import (
    _extracted_source_backup,
    _run,
    _verify_source_backup,
)


def _write_backup(directory: Path, payload: bytes = b"sqlite-image") -> Path:
    backup = directory / "plugin_market-20260810-120000.db.gz"
    with gzip.open(backup, "wb") as compressed:
        compressed.write(payload)
    checksum = hashlib.sha256(backup.read_bytes()).hexdigest()
    backup.with_suffix(backup.suffix + ".sha256").write_text(
        f"{checksum}  {backup.name}\n", encoding="utf-8"
    )
    return backup


def test_verified_backup_is_extracted_to_disposable_sqlite_image(tmp_path):
    backup = _write_backup(tmp_path)

    with _extracted_source_backup(backup) as database:
        assert database.read_bytes() == b"sqlite-image"
        extracted_path = database

    assert not extracted_path.exists()


def test_source_backup_rejects_checksum_mismatch(tmp_path):
    backup = _write_backup(tmp_path)
    backup.write_bytes(b"tampered")

    with pytest.raises(SystemExit, match="SHA-256 mismatch"):
        _verify_source_backup(backup)


def _migration_arguments(tmp_path: Path, *, mode: str, database: str):
    target_url = tmp_path / "target-url"
    target_url.write_text(
        f"postgresql+asyncpg://market:secret@market-db/{database}\n",
        encoding="utf-8",
    )
    return argparse.Namespace(
        source_backup=tmp_path / "missing.db.gz",
        target_database_url_file=target_url,
        expected_target_database=database,
        expected_target_host="market-db" if mode == "rehearsal" else None,
        mode=mode,
        report=tmp_path / "report.json",
        batch_size=500,
        confirm_writers_stopped=False,
    )


def test_rehearsal_requires_exact_isolated_database_name(tmp_path):
    args = _migration_arguments(tmp_path, mode="rehearsal", database="neko_market")

    with pytest.raises(SystemExit, match="must be neko_market_rehearsal"):
        asyncio.run(_run(args))


def test_rehearsal_rejects_external_target_host(tmp_path):
    args = _migration_arguments(
        tmp_path, mode="rehearsal", database="neko_market_rehearsal"
    )
    args.target_database_url_file.write_text(
        "postgresql+asyncpg://market:secret@db.example.com/neko_market_rehearsal\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="target host"):
        asyncio.run(_run(args))


def test_cutover_requires_explicit_stopped_writer_confirmation(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("MARKET_CONFIRM_WRITERS_STOPPED", raising=False)
    args = _migration_arguments(tmp_path, mode="cutover", database="neko_market")

    with pytest.raises(SystemExit, match="confirm-writers-stopped"):
        asyncio.run(_run(args))


def test_cutover_rejects_external_target_host(tmp_path):
    args = _migration_arguments(tmp_path, mode="cutover", database="neko_market")
    args.expected_target_host = "market-db"
    args.confirm_writers_stopped = True
    args.target_database_url_file.write_text(
        "postgresql+asyncpg://market:secret@db.example.com/neko_market\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="target host"):
        asyncio.run(_run(args))
