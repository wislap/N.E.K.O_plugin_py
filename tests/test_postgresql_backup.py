from __future__ import annotations

import os
import subprocess
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _backup_environment(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    pgpass = tmp_path / "pgpass"
    pgpass.write_text("database:5432:market:backup:secret\n", encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _write_executable(
        fake_bin / "pg_dump",
        """#!/bin/sh
set -eu
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--file" ]; then
    shift
    printf 'verified fake dump' > "$1"
    exit 0
  fi
  shift
done
exit 2
""",
    )
    _write_executable(fake_bin / "pg_restore", "#!/bin/sh\nexit 0\n")

    environment = {
        **os.environ,
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "POSTGRES_HOST": "database",
        "POSTGRES_DB": "market",
        "POSTGRES_BACKUP_USER": "backup",
        "POSTGRES_BACKUP_PGPASS_FILE": str(pgpass),
        "POSTGRES_BACKUP_DIR": str(backup_dir),
    }
    return backup_dir, fake_bin, environment


def test_postgresql_backup_publishes_a_portable_verified_pair(tmp_path):
    backup_dir, _fake_bin, environment = _backup_environment(tmp_path)
    completed = subprocess.run(
        [str(REPOSITORY / "scripts" / "backup_postgresql.sh")],
        capture_output=True,
        text=True,
        env=environment,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    dumps = list(backup_dir.glob("neko-market-*.dump"))
    assert len(dumps) == 1
    checksum = dumps[0].with_suffix(".dump.sha256")
    assert checksum.is_file()
    checksum_text = checksum.read_text(encoding="utf-8")
    assert str(backup_dir) not in checksum_text
    assert dumps[0].name in checksum_text
    verified = subprocess.run(
        ["sha256sum", "-c", checksum.name],
        cwd=backup_dir,
        capture_output=True,
        text=True,
    )
    assert verified.returncode == 0, verified.stdout + verified.stderr


def test_postgresql_backup_does_not_publish_dump_when_checksum_fails(tmp_path):
    backup_dir, fake_bin, environment = _backup_environment(tmp_path)
    _write_executable(fake_bin / "sha256sum", "#!/bin/sh\nexit 1\n")

    completed = subprocess.run(
        [str(REPOSITORY / "scripts" / "backup_postgresql.sh")],
        capture_output=True,
        text=True,
        env=environment,
    )

    assert completed.returncode != 0
    assert list(backup_dir.glob("neko-market-*.dump")) == []
    assert list(backup_dir.glob("neko-market-*.dump.sha256")) == []
