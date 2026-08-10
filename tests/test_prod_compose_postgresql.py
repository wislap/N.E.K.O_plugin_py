from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]
SECRET_KEYS = (
    "MARKET_PG_ADMIN_PASSWORD_FILE",
    "MARKET_PG_APP_PASSWORD_FILE",
    "MARKET_PG_MIGRATOR_PASSWORD_FILE",
    "MARKET_PG_APP_DATABASE_URL_FILE",
    "MARKET_PG_MIGRATION_DATABASE_URL_FILE",
    "MARKET_PG_BACKUP_PGPASS_FILE",
)


def test_wrapper_validates_secret_path_overrides_from_production_env(tmp_path):
    root = tmp_path / "market"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    wrapper = scripts / "prod_compose.sh"
    shutil.copy2(REPOSITORY / "scripts" / "prod_compose.sh", wrapper)
    (root / ".env.production.example").write_text("", encoding="utf-8")
    (root / "docker-compose.prod.yml").write_text("services: {}\n", encoding="utf-8")
    (root / "docker-compose.postgres.yml").write_text(
        "services: {}\n", encoding="utf-8"
    )

    secret_dir = root / "external-secrets"
    secret_dir.mkdir()
    secret_lines = []
    for key in SECRET_KEYS:
        secret = secret_dir / key.lower()
        secret.write_text("test-only\n", encoding="utf-8")
        secret_lines.append(f'{key}="external-secrets/{secret.name}"')
    (root / ".env.production").write_text(
        "\n".join(secret_lines) + "\n", encoding="utf-8"
    )

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_args = tmp_path / "docker-args"
    docker = fake_bin / "docker"
    docker.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" > "$DOCKER_ARGS_FILE"\n',
        encoding="utf-8",
    )
    docker.chmod(0o755)
    completed = subprocess.run(
        [str(wrapper), "postgres-config"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "DOCKER_ARGS_FILE": str(docker_args),
        },
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert docker_args.read_text(encoding="utf-8").strip().endswith("config")
