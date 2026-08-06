from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
NETWORK_WRAPPER = ROOT_DIR / "scripts" / "test_cloud_github_network.sh"
PARTIAL_REPORT = '{"version":1,"summary":{"attempts":12'
PROCESS_WATCHDOG_SECONDS = 5


class CloudNetworkPartialReportPublished(AssertionError):
    """A truncated SSH payload was retained as a final JSON report."""


def _write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _run_wrapper(
    tmp_path: Path,
    *,
    ssh_stdout: str,
    ssh_status: int,
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    ssh_calls = tmp_path / "ssh-calls.txt"
    _write_executable(
        binary_directory / "ssh",
        """#!/bin/sh
cat >/dev/null
printf 'ssh\n' >> "$FAKE_SSH_CALLS"
printf '%s' "${FAKE_SSH_STDOUT:-}"
exit "${FAKE_SSH_STATUS:-0}"
""",
    )
    _write_executable(
        binary_directory / "date",
        """#!/bin/sh
printf '20260806T120000Z\n'
""",
    )
    report_directory = tmp_path / "reports"
    environment = {
        **os.environ,
        "PATH": f"{binary_directory}{os.pathsep}{os.environ['PATH']}",
        "MARKET_NETWORK_SSH_TARGET": "probe@example.invalid",
        "MARKET_NETWORK_REPORT_DIR": str(report_directory),
        "FAKE_SSH_STDOUT": ssh_stdout,
        "FAKE_SSH_STATUS": str(ssh_status),
        "FAKE_SSH_CALLS": str(ssh_calls),
    }
    result = subprocess.run(
        [str(NETWORK_WRAPPER)],
        cwd=ROOT_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=PROCESS_WATCHDOG_SECONDS,
        check=False,
    )
    return result, report_directory, ssh_calls


@pytest.mark.xfail(
    strict=True,
    raises=CloudNetworkPartialReportPublished,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#68: the cloud network wrapper "
        "publishes truncated SSH output and loses exit 255"
    ),
)
def test_cloud_wrapper_does_not_publish_partial_json_after_ssh_disconnect(
    tmp_path: Path,
) -> None:
    result, report_directory, ssh_calls = _run_wrapper(
        tmp_path,
        ssh_stdout=PARTIAL_REPORT,
        ssh_status=255,
    )

    reports = list(report_directory.glob("github-network-*.json"))
    calls = ssh_calls.read_text(encoding="utf-8").splitlines()
    exact_current_bug = (
        result.returncode == 1
        and result.stdout == ""
        and "Traceback (most recent call last)" in result.stderr
        and "json.decoder.JSONDecodeError" in result.stderr
        and "Expecting ',' delimiter" in result.stderr
        and len(reports) == 1
        and reports[0].read_text(encoding="utf-8") == PARTIAL_REPORT
        and calls == ["ssh"]
    )
    if exact_current_bug:
        raise CloudNetworkPartialReportPublished(
            "the wrapper replaced SSH exit 255 with JSON parser exit 1 and left "
            "the exact truncated bytes under a final .json name"
        )

    assert result.returncode == 255
    assert result.stdout == ""
    assert any(
        category in result.stderr.lower()
        for category in ("invalid", "malformed", "corrupt")
    )
    assert "Traceback" not in result.stderr
    assert "JSONDecodeError" not in result.stderr
    assert reports == []
    assert calls == ["ssh"]


def test_cloud_wrapper_publishes_valid_json_and_preserves_probe_failure_status(
    tmp_path: Path,
) -> None:
    valid_report = {
        "version": 1,
        "exit_code": 14,
        "exit_meaning": "high failure rate or mixed failures",
        "summary": {
            "attempts": 2,
            "successes": 1,
            "failures": 1,
            "failure_rate": 0.5,
            "failures_by_stage": {"tls": 1},
            "hosts": {
                "api.github.com": {
                    "attempts": 1,
                    "successes": 1,
                    "failures": 0,
                    "failure_rate": 0.0,
                },
                "github.com": {
                    "attempts": 1,
                    "successes": 0,
                    "failures": 1,
                    "failure_rate": 1.0,
                },
            },
            "max_failure_rate": 0.0,
        },
        "results": [
            {
                "host": "api.github.com",
                "round": 1,
                "ok": True,
                "stage": "ok",
                "error": None,
                "system_addresses": ["192.0.2.10"],
                "remote_ip": "192.0.2.10",
                "status": 200,
                "bytes_read": 32,
                "timings_ms": {
                    "dns": 1.0,
                    "connect": 2.0,
                    "tls": 3.0,
                    "ttfb": 4.0,
                    "total": 10.0,
                },
            },
            {
                "host": "github.com",
                "round": 1,
                "ok": False,
                "stage": "tls",
                "error": "SSLError: certificate verification failed",
                "system_addresses": ["192.0.2.20"],
                "remote_ip": "192.0.2.20",
                "status": None,
                "bytes_read": 0,
                "timings_ms": {
                    "dns": 1.0,
                    "connect": 2.0,
                    "tls": 3.0,
                    "ttfb": None,
                    "total": 6.0,
                },
            },
        ],
        "doh_context": {},
    }
    result, report_directory, ssh_calls = _run_wrapper(
        tmp_path,
        ssh_stdout=json.dumps(valid_report),
        ssh_status=14,
    )

    assert result.returncode == 14
    assert result.stderr == ""
    assert "GitHub network: 1/2 passed; failure rate 50.00%" in result.stdout
    assert "- api.github.com: 1/1 passed" in result.stdout
    assert "- github.com: 0/1 passed" in result.stdout
    reports = list(report_directory.glob("github-network-*.json"))
    assert [report.name for report in reports] == [
        "github-network-20260806T120000Z.json"
    ]
    assert json.loads(reports[0].read_text(encoding="utf-8")) == valid_report
    assert ssh_calls.read_text(encoding="utf-8").splitlines() == ["ssh"]
