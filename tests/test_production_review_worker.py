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
    workspace_root = tmp_path / "review-workspaces"
    workspace_root.mkdir()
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
        env={
            **os.environ,
            "MARKET_REVIEW_WORKSPACE_ROOT": str(workspace_root),
        },
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout), workspace_root


def test_production_worker_is_the_only_service_with_docker_host_access(tmp_path: Path):
    compose, _ = production_compose(tmp_path)
    services = compose["services"]
    assert isinstance(services, dict)

    worker = services["review-worker"]
    worker_volumes = worker["volumes"]
    assert any(
        volume.get("source") == "/var/run/docker.sock"
        and volume.get("target") == "/var/run/docker.sock"
        for volume in worker_volumes
    )

    for name, service in services.items():
        if name == "review-worker":
            continue
        assert all(
            volume.get("target") != "/var/run/docker.sock"
            for volume in service.get("volumes", [])
        ), name


def test_production_worker_shares_market_data_and_uses_an_isolated_host_workspace(
    tmp_path: Path,
):
    compose, workspace_root = production_compose(tmp_path)
    worker = compose["services"]["review-worker"]

    assert worker["build"]["dockerfile"] == "Dockerfile.review-worker.prod"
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
    assert any(
        volume.get("source") == str(workspace_root)
        and volume.get("target") == "/var/lib/neko-review-workspaces"
        for volume in volumes
    )
    assert (
        worker["environment"]["REVIEW_WORKSPACE_ROOT"]
        == "/var/lib/neko-review-workspaces"
    )
    assert worker["environment"]["REVIEW_DOCKER_WORKSPACE_ROOT"] == str(workspace_root)
    assert worker["environment"]["REVIEW_WORKER_ID"] == "review-worker-1"
    assert worker["environment"]["REVIEW_JOB_MAX_ATTEMPTS"] == "3"
    assert worker["environment"]["REVIEW_JOB_RETRY_DELAY_SECONDS"] == "30"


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
