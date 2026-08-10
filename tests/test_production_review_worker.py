from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[1]


def production_compose(tmp_path: Path) -> tuple[dict[str, object], Path]:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose is not installed")
    shutil.copyfile(
        REPOSITORY / ".env.production.example",
        tmp_path / ".env.production",
    )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--project-directory",
            str(tmp_path),
            "--env-file",
            str(tmp_path / ".env.production"),
            "-f",
            str(REPOSITORY / "docker-compose.prod.yml"),
            "config",
            "--format",
            "json",
        ],
        cwd=REPOSITORY,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout), tmp_path


def postgres_production_compose(tmp_path: Path) -> dict[str, object]:
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose is not installed")
    environment_file = tmp_path / ".env.production"
    shutil.copyfile(REPOSITORY / ".env.production.example", environment_file)
    environment = dict(os.environ)
    for name in (
        "market_pg_admin_password",
        "market_pg_app_password",
        "market_pg_migrator_password",
        "market_pg_app_database_url",
        "market_pg_migration_database_url",
        "market_pg_backup_pgpass",
    ):
        secret = tmp_path / name
        secret.write_text("compose-contract-only", encoding="utf-8")
        environment[f"MARKET_PG_{name.removeprefix('market_pg_').upper()}_FILE"] = (
            str(secret)
        )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--project-directory",
            str(tmp_path),
            "--env-file",
            str(environment_file),
            "-f",
            str(REPOSITORY / "docker-compose.prod.yml"),
            "-f",
            str(REPOSITORY / "docker-compose.postgres.yml"),
            "--profile",
            "postgres-cutover",
            "config",
            "--format",
            "json",
        ],
        cwd=REPOSITORY,
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    return json.loads(result.stdout)


def test_production_services_do_not_mount_the_docker_socket(tmp_path: Path):
    compose, _ = production_compose(tmp_path)
    services = compose["services"]
    assert isinstance(services, dict)

    for name, service in services.items():
        assert all(
            volume.get("target") != "/var/run/docker.sock"
            for volume in service.get("volumes", [])
        ), name


def test_production_worker_shares_only_market_data(
    tmp_path: Path,
):
    compose, _ = production_compose(tmp_path)
    worker = compose["services"]["review-worker"]

    assert worker["build"]["dockerfile"] == "Dockerfile.review-worker.prod"
    assert worker["build"]["args"]["APT_MIRROR"] == ""
    assert worker.get("ports", []) == []
    assert worker["read_only"] is True
    assert "ALL" in worker["cap_drop"]
    assert "no-new-privileges:true" in worker["security_opt"]
    assert worker["stop_grace_period"] == "15m0s"
    assert (
        worker["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    )

    volumes = worker["volumes"]
    assert any(
        volume.get("source") == "market_data" and volume.get("target") == "/data"
        for volume in volumes
    )
    assert len(volumes) == 1
    assert worker["environment"]["REVIEW_WORKER_ID"] == "review-worker-1"
    assert worker["environment"]["REVIEW_JOB_MAX_ATTEMPTS"] == "10"
    assert worker["environment"]["REVIEW_JOB_RETRY_DELAY_SECONDS"] == "60"


def test_web_image_and_services_do_not_gain_review_runner_tools_or_mounts(
    tmp_path: Path,
):
    compose, _ = production_compose(tmp_path)
    services = compose["services"]
    for name in ("backend", "frontend", "caddy"):
        service = services[name]
        assert all(
            volume.get("target")
            not in {"/var/run/docker.sock", "/var/lib/neko-review-workspaces"}
            for volume in service.get("volumes", [])
        )

    backend_dockerfile = (REPOSITORY / "Dockerfile.backend.prod").read_text()
    assert "docker" not in backend_dockerfile.lower()
    assert "apt-get install" not in backend_dockerfile.lower()


def test_production_caddy_sets_baseline_browser_security_headers():
    caddyfile = (REPOSITORY / "Caddyfile.prod").read_text()

    assert "X-Content-Type-Options nosniff" in caddyfile
    assert "X-Frame-Options DENY" in caddyfile
    assert "Referrer-Policy strict-origin-when-cross-origin" in caddyfile


def test_production_caddy_and_backend_share_the_request_body_limit():
    caddyfile = (REPOSITORY / "Caddyfile.prod").read_text()
    environment = (REPOSITORY / ".env.production.example").read_text()

    assert "request_body" in caddyfile
    assert "max_size {$MAX_REQUEST_BODY_BYTES:262144}" in caddyfile
    assert "MAX_REQUEST_BODY_BYTES=262144" in environment


def test_production_readiness_bypasses_spa_and_drives_backend_healthcheck():
    caddyfile = (REPOSITORY / "Caddyfile.prod").read_text()
    compose = (REPOSITORY / "docker-compose.prod.yml").read_text()

    assert "handle /ready" in caddyfile
    assert "urlopen('http://127.0.0.1:8000/ready'" in compose


def test_postgresql_override_pins_pg18_and_keeps_database_internal():
    compose = (REPOSITORY / "docker-compose.postgres.yml").read_text()
    role_bootstrap = (
        REPOSITORY / "scripts" / "init_postgresql_roles.sh"
    ).read_text()
    wrapper = (REPOSITORY / "scripts" / "prod_compose.sh").read_text()

    assert "postgres:18.4-trixie" in compose
    assert "market_pg_data:/var/lib/postgresql" in compose
    assert "PGDATA: /var/lib/postgresql/18/docker" in compose
    assert "shared_preload_libraries=pg_stat_statements" in compose
    assert "CREATE EXTENSION IF NOT EXISTS pg_stat_statements" in role_bootstrap
    assert "postgres-stats" in wrapper
    assert "internal: true" in compose
    assert "DATABASE_URL_FILE: /run/secrets/market_pg_app_database_url" in compose
    assert "ports:" not in compose


def test_postgresql_backup_is_locked_and_writes_portable_checksum():
    script = (REPOSITORY / "scripts" / "backup_postgresql.sh").read_text()

    assert "flock -n 9" in script
    assert "mktemp \"$backup_dir/" in script
    assert "checksum_output=$(sha256sum \"$partial\")" in script
    assert 'if [ "$publication_complete" -ne 1 ]' in script
    assert script.index('mv "$checksum_partial" "${final}.sha256"') < script.index(
        'mv "$partial" "$final"'
    )


def test_postgresql_reference_bootstrap_is_an_explicit_one_shot_service():
    compose = (REPOSITORY / "docker-compose.postgres.yml").read_text()
    wrapper = (REPOSITORY / "scripts" / "prod_compose.sh").read_text()

    assert "postgres-bootstrap:" in compose
    assert "bootstrap_postgresql_reference_data.py" in compose
    assert "migrate:\n        condition: service_completed_successfully" in compose
    assert "postgres-init)" in wrapper


def test_postgresql_data_copy_rehearsal_isolated_from_production_project():
    compose = (REPOSITORY / "docker-compose.postgres-rehearsal.yml").read_text()
    wrapper = (REPOSITORY / "scripts" / "prod_compose.sh").read_text()

    assert "POSTGRES_DB: neko_market_rehearsal" in compose
    assert "--expected-target-database" in compose
    assert "- neko_market_rehearsal" in compose
    assert ":/migration:ro" in compose
    assert "--project-name neko-market-pg-rehearsal" in wrapper
    assert "postgres-rehearse-copy)" in wrapper
    preflight = 'python3 "$ROOT_DIR/scripts/validate_postgresql_target.py"'
    compose_run = "compose_postgres_rehearsal --profile postgres-rehearsal"
    assert preflight in wrapper
    assert wrapper.index(preflight) < wrapper.index(compose_run)


def test_postgresql_cutover_copy_requires_stopped_writers_and_exact_target():
    compose = (REPOSITORY / "docker-compose.postgres.yml").read_text()
    wrapper = (REPOSITORY / "scripts" / "prod_compose.sh").read_text()

    assert "postgres-cutover-copy:" in compose
    assert "--mode\n      - cutover" in compose
    assert "--confirm-writers-stopped" in compose
    assert "--expected-target-host\n      - market-db" in compose
    assert "market_pg_migration_database_url" in compose
    assert "postgres-cutover-copy --confirm-writers-stopped" in wrapper
    assert "ensure_market_writers_stopped" in wrapper
    assert "--expected-host market-db" in wrapper
    assert "--expected-database neko_market" in wrapper
    assert wrapper.index("ensure_market_writers_stopped") < wrapper.index(
        "compose_postgres --profile postgres-cutover"
    )


def test_postgresql_cutover_service_renders_as_locked_one_shot(tmp_path):
    compose = postgres_production_compose(tmp_path)
    service = compose["services"]["postgres-cutover-copy"]

    assert service["profiles"] == ["postgres-cutover"]
    assert service["restart"] == "no"
    assert service["read_only"] is True
    assert "ALL" in service["cap_drop"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert service["depends_on"]["migrate"]["condition"] == (
        "service_completed_successfully"
    )
    assert service["command"][-1] == "--confirm-writers-stopped"
    assert service["command"][service["command"].index("--mode") + 1] == "cutover"


def test_production_setup_does_not_request_retired_local_admin_credentials():
    deployment_surfaces = (
        REPOSITORY / ".env.production.example",
        REPOSITORY / "scripts/prod_compose.sh",
        REPOSITORY / "docs/production-deploy.md",
    )

    for path in deployment_surfaces:
        assert "INITIAL_ADMIN_" not in path.read_text(), path
