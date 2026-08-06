from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGE_CHECKER = ROOT_DIR / "scripts" / "check_github_package.py"
PACKAGE_WRAPPER = ROOT_DIR / "scripts" / "test_cloud_github_package.sh"
NETWORK_WRAPPER = ROOT_DIR / "scripts" / "test_cloud_github_network.sh"
PACKAGE_BYTES = b"immutable-neko-plugin-fixture\n"
PACKAGE_SHA256 = hashlib.sha256(PACKAGE_BYTES).hexdigest()


@contextmanager
def intermittently_failing_package_server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        request_number = 0

        def do_GET(self) -> None:
            type(self).request_number += 1
            if type(self).request_number == 2:
                self.send_response(503)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(PACKAGE_BYTES)))
            self.end_headers()
            self.wfile.write(PACKAGE_BYTES)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/asset.neko-plugin"
    finally:
        server.shutdown()
        thread.join()


def _write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _fake_ssh_path(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    _write_executable(
        bin_dir / "ssh",
        """#!/bin/sh
cat >/dev/null
printf '%s' "${FAKE_SSH_STDOUT:-}"
exit "${FAKE_SSH_STATUS:-0}"
        """,
    )
    _write_executable(
        bin_dir / "date",
        """#!/bin/sh
printf '20260806T120000Z\n'
""",
    )
    return bin_dir


def _run_wrapper(
    wrapper: Path,
    tmp_path: Path,
    *,
    stdout: str,
    status: int,
) -> subprocess.CompletedProcess[str]:
    bin_dir = _fake_ssh_path(tmp_path)
    report_dir = tmp_path / "reports"
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "MARKET_NETWORK_SSH_TARGET": "probe@example.invalid",
        "MARKET_NETWORK_REPORT_DIR": str(report_dir),
        "FAKE_SSH_STDOUT": stdout,
        "FAKE_SSH_STATUS": str(status),
    }
    return subprocess.run(
        [str(wrapper)],
        cwd=ROOT_DIR,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_package_checker_classifies_mixed_multi_round_results_as_unstable():
    with intermittently_failing_package_server() as url:
        result = subprocess.run(
            [
                sys.executable,
                str(PACKAGE_CHECKER),
                "--url",
                url,
                "--expected-size",
                str(len(PACKAGE_BYTES)),
                "--expected-sha256",
                PACKAGE_SHA256,
                "--rounds",
                "3",
                "--timeout",
                "2",
                "--json",
            ],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            check=False,
        )

    assert result.returncode == 14, result.stderr
    report = json.loads(result.stdout)
    assert report["summary"] == {
        "attempt_count": 3,
        "failure_count": 1,
        "failure_stages": ["http"],
        "success_count": 2,
        "success_rate": pytest.approx(2 / 3),
    }
    assert [attempt["stage"] for attempt in report["attempts"]] == ["ok", "http", "ok"]


def test_package_cloud_wrapper_preserves_valid_report_when_probe_is_unstable(tmp_path: Path):
    report = {
        "asset": {
            "url": "https://github.com/example/repo/releases/download/v1/plugin.neko-plugin",
            "expected_size": 42,
            "expected_sha256": "a" * 64,
        },
        "summary": {
            "attempt_count": 3,
            "success_count": 2,
            "failure_count": 1,
            "success_rate": 2 / 3,
            "failure_stages": ["network"],
        },
        "attempts": [
            {
                "round": 1,
                "stage": "network",
                "status": None,
                "bytes_read": 0,
                "total_ms": 30_000,
                "redirects": 0,
            }
        ],
    }
    result = _run_wrapper(
        PACKAGE_WRAPPER,
        tmp_path,
        stdout=json.dumps(report),
        status=14,
    )

    assert result.returncode == 14
    saved_reports = list((tmp_path / "reports").glob("github-package-*.json"))
    assert len(saved_reports) == 1
    assert json.loads(saved_reports[0].read_text(encoding="utf-8")) == report
    assert "2/3 passed" in result.stdout


def test_network_cloud_wrapper_removes_empty_report_after_ssh_failure(tmp_path: Path):
    result = _run_wrapper(
        NETWORK_WRAPPER,
        tmp_path,
        stdout="",
        status=255,
    )

    assert result.returncode == 255
    assert list((tmp_path / "reports").glob("github-network-*.json")) == []
    assert "Cloud probe produced no report (ssh/probe exit 255)." in result.stderr


@pytest.mark.parametrize("wrapper", [NETWORK_WRAPPER, PACKAGE_WRAPPER])
def test_cloud_wrapper_rejects_empty_success_report(
    tmp_path: Path,
    wrapper: Path,
):
    result = _run_wrapper(wrapper, tmp_path, stdout="", status=0)

    assert result.returncode == 2
    assert list((tmp_path / "reports").iterdir()) == []
    assert "produced no report" in result.stderr


@pytest.mark.parametrize(
    ("wrapper", "report"),
    [
        pytest.param(
            NETWORK_WRAPPER,
            {"summary": {"hosts": {"github.com": None}}},
            id="network",
        ),
        pytest.param(
            PACKAGE_WRAPPER,
            {"asset": {}, "summary": {}, "attempts": []},
            id="package",
        ),
    ],
)
def test_cloud_wrapper_rejects_well_formed_report_with_invalid_shape(
    tmp_path: Path,
    wrapper: Path,
    report: dict,
):
    result = _run_wrapper(
        wrapper,
        tmp_path,
        stdout=json.dumps(report),
        status=0,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert list((tmp_path / "reports").iterdir()) == []
    assert "invalid" in result.stderr.lower()
    assert "Traceback" not in result.stderr


def test_package_cloud_wrapper_preserves_each_report_when_runs_start_in_same_second(tmp_path: Path):
    first_report = {
        "asset": {"expected_size": 42, "expected_sha256": "a" * 64},
        "summary": {"attempt_count": 1, "success_count": 1, "success_rate": 1.0},
        "attempts": [],
    }
    second_report = {
        "asset": {"expected_size": 42, "expected_sha256": "a" * 64},
        "summary": {"attempt_count": 1, "success_count": 0, "success_rate": 0.0},
        "attempts": [],
    }

    first = _run_wrapper(
        PACKAGE_WRAPPER,
        tmp_path,
        stdout=json.dumps(first_report),
        status=0,
    )
    second = _run_wrapper(
        PACKAGE_WRAPPER,
        tmp_path,
        stdout=json.dumps(second_report),
        status=14,
    )

    assert first.returncode == 0
    assert second.returncode == 14
    saved_reports = list((tmp_path / "reports").glob("github-package-*.json"))
    assert len(saved_reports) == 2
