from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGE_WRAPPER = ROOT_DIR / "scripts" / "test_cloud_github_package.sh"
PARTIAL_REPORT = '{"asset":{"expected_size":36393'
PROCESS_WATCHDOG_SECONDS = 5
PACKAGE_SHA256 = "4a374de2d6b9ce3e65698fb522e286e91bbd81890f18d6d90f064b267a95f839"


class CloudPackagePartialReportPublished(AssertionError):
    """SSH output became visible under a final name before atomic publication."""


def _write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _live_process_group_members(process_group: int) -> list[int]:
    members: list[int] = []
    for stat_path in Path("/proc").glob("[0-9]*/stat"):
        try:
            process_id = int(stat_path.parent.name)
            fields = stat_path.read_text(encoding="utf-8").rsplit(") ", 1)[1].split()
            state = fields[0]
            process_group_id = int(fields[2])
        except (FileNotFoundError, PermissionError, ValueError):
            continue
        if process_group_id == process_group and state != "Z":
            members.append(process_id)
    return members


def _wait_for_process_group_exit(process_group: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _live_process_group_members(process_group):
            return True
        time.sleep(0.005)
    return not _live_process_group_members(process_group)


def _terminate_process_group(process: subprocess.Popen[str]) -> None:
    process_group = process.pid
    if _live_process_group_members(process_group):
        try:
            os.killpg(process_group, signal.SIGTERM)
        except ProcessLookupError:
            pass
    if not _wait_for_process_group_exit(process_group, 0.5):
        try:
            os.killpg(process_group, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if not _wait_for_process_group_exit(process_group, PROCESS_WATCHDOG_SECONDS):
        raise AssertionError(
            f"process group {process_group} survived cleanup: "
            f"{_live_process_group_members(process_group)}"
        )
    if process.poll() is None:
        process.kill()
    try:
        process.communicate(timeout=PROCESS_WATCHDOG_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise AssertionError(
            "package wrapper pipes remained open after process-group cleanup"
        ) from error


def _wait_for_text(path: Path, expected: str) -> None:
    deadline = time.monotonic() + PROCESS_WATCHDOG_SECONDS
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8") == expected:
            return
        time.sleep(0.005)
    raise AssertionError(f"{path} did not contain {expected!r} within the watchdog")


@dataclass(frozen=True)
class _RunningWrapper:
    process: subprocess.Popen[str]
    report_directory: Path
    ssh_calls: Path
    ssh_ready: Path
    ssh_release: Path


def _start_wrapper(
    tmp_path: Path,
    *,
    ssh_prefix: str,
    ssh_suffix: str,
    ssh_status: int,
) -> _RunningWrapper:
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    ssh_calls = tmp_path / "ssh-calls.txt"
    ssh_ready = tmp_path / "ssh-ready.txt"
    ssh_release = tmp_path / "ssh-release"
    _write_executable(
        binary_directory / "ssh",
        """#!/bin/sh
cat >/dev/null
printf 'ssh\n' >> "$FAKE_SSH_CALLS"
printf '%s' "${FAKE_SSH_PREFIX:-}"
printf ready > "$FAKE_SSH_READY"
while [ ! -e "$FAKE_SSH_RELEASE" ]; do
  sleep 0.01
done
printf '%s' "${FAKE_SSH_SUFFIX:-}"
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
    process: subprocess.Popen[str] = subprocess.Popen(
        [str(PACKAGE_WRAPPER)],
        cwd=ROOT_DIR,
        env={
            **os.environ,
            "PATH": f"{binary_directory}{os.pathsep}{os.environ['PATH']}",
            "MARKET_NETWORK_SSH_TARGET": "probe@example.invalid",
            "MARKET_NETWORK_REPORT_DIR": str(report_directory),
            "FAKE_SSH_PREFIX": ssh_prefix,
            "FAKE_SSH_SUFFIX": ssh_suffix,
            "FAKE_SSH_STATUS": str(ssh_status),
            "FAKE_SSH_CALLS": str(ssh_calls),
            "FAKE_SSH_READY": str(ssh_ready),
            "FAKE_SSH_RELEASE": str(ssh_release),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        _wait_for_text(ssh_ready, "ready")
        assert process.poll() is None, "wrapper exited before the transport release gate"
    except BaseException:
        ssh_release.touch()
        _terminate_process_group(process)
        raise
    return _RunningWrapper(
        process=process,
        report_directory=report_directory,
        ssh_calls=ssh_calls,
        ssh_ready=ssh_ready,
        ssh_release=ssh_release,
    )


def _finish_wrapper(running: _RunningWrapper) -> subprocess.CompletedProcess[str]:
    process = running.process
    running.ssh_release.touch()
    try:
        stdout, stderr = process.communicate(timeout=PROCESS_WATCHDOG_SECONDS)
    except subprocess.TimeoutExpired as error:
        _terminate_process_group(process)
        raise AssertionError("cloud package wrapper exceeded its watchdog") from error
    return subprocess.CompletedProcess(
        process.args,
        process.returncode,
        stdout,
        stderr,
    )


@pytest.mark.xfail(
    strict=True,
    raises=CloudPackagePartialReportPublished,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#68: the cloud package wrapper "
        "publishes truncated SSH output and loses exit 255"
    ),
)
def test_package_wrapper_rejects_partial_json_and_preserves_ssh_status(
    tmp_path: Path,
) -> None:
    if os.name != "posix" or not Path("/proc").is_dir():
        pytest.skip("the package wrapper process test requires Linux process groups")

    running = _start_wrapper(
        tmp_path,
        ssh_prefix=PARTIAL_REPORT,
        ssh_suffix="",
        ssh_status=255,
    )
    reports_during_write = list(
        running.report_directory.glob("github-package-*.json")
    )
    partial_was_published_during_write = (
        len(reports_during_write) == 1
        and reports_during_write[0].read_text(encoding="utf-8") == PARTIAL_REPORT
    )
    try:
        result = _finish_wrapper(running)
    finally:
        running.ssh_release.touch()
        _terminate_process_group(running.process)

    reports = list(running.report_directory.glob("github-package-*.json"))
    calls = running.ssh_calls.read_text(encoding="utf-8").splitlines()
    exact_current_bug = (
        partial_was_published_during_write
        and result.returncode == 1
        and result.stdout == ""
        and "Traceback (most recent call last)" in result.stderr
        and "json.decoder.JSONDecodeError" in result.stderr
        and "Expecting ',' delimiter" in result.stderr
        and len(reports) == 1
        and reports[0].read_text(encoding="utf-8") == PARTIAL_REPORT
        and calls == ["ssh"]
    )
    if exact_current_bug:
        raise CloudPackagePartialReportPublished(
            "the package wrapper exposed truncated bytes under a final name "
            "before release, replaced SSH exit 255 with parser exit 1, and "
            "retained those bytes as a final .json report"
        )

    assert result.returncode == 255
    assert result.stdout == ""
    assert result.stderr.strip()
    diagnostic = result.stderr.lower()
    assert any(subject in diagnostic for subject in ("json", "report"))
    assert any(
        meaning in diagnostic
        for meaning in ("parse", "valid", "malform", "corrupt", "format")
    )
    assert "Traceback" not in result.stderr
    assert "JSONDecodeError" not in result.stderr
    assert reports_during_write == []
    assert reports == []
    assert calls == ["ssh"]


def _valid_report(*, successful: bool) -> dict:
    success_count = 1 if successful else 0
    stage = "ok" if successful else "network"
    return {
        "asset": {
            "url": "https://github.com/example/repo/releases/download/v1/plugin.neko-plugin",
            "expected_size": 36393,
            "expected_sha256": PACKAGE_SHA256,
        },
        "summary": {
            "attempt_count": 1,
            "success_count": success_count,
            "failure_count": 1 - success_count,
            "success_rate": float(success_count),
            "failure_stages": [] if successful else [stage],
        },
        "attempts": [
            {
                "round": 1,
                "ok": successful,
                "stage": stage,
                "error": None if successful else "TimeoutError: controlled failure",
                "source_url": "https://github.com/example/repo/releases/download/v1/plugin.neko-plugin",
                "final_url": (
                    "https://release-assets.githubusercontent.com/fixture"
                    if successful
                    else None
                ),
                "status": 200 if successful else None,
                "redirects": 1 if successful else 0,
                "bytes_read": 36393 if successful else 0,
                "sha256": PACKAGE_SHA256 if successful else None,
                "total_ms": 12.5 if successful else 30_000.0,
            }
        ],
    }


@pytest.mark.parametrize(
    ("ssh_status", "successful"),
    [
        pytest.param(0, True, id="success"),
        pytest.param(14, False, id="valid-nonzero"),
    ],
)
@pytest.mark.xfail(
    strict=True,
    raises=CloudPackagePartialReportPublished,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#68: the cloud package wrapper "
        "exposes a final report path while SSH is still writing"
    ),
)
def test_package_wrapper_publishes_one_complete_report_and_preserves_status(
    tmp_path: Path,
    ssh_status: int,
    successful: bool,
) -> None:
    if os.name != "posix" or not Path("/proc").is_dir():
        pytest.skip("the package wrapper process test requires Linux process groups")
    valid_report = _valid_report(successful=successful)
    serialized_report = json.dumps(valid_report)
    split_at = len(serialized_report) // 2
    running = _start_wrapper(
        tmp_path,
        ssh_prefix=serialized_report[:split_at],
        ssh_suffix=serialized_report[split_at:],
        ssh_status=ssh_status,
    )
    reports_during_write = list(
        running.report_directory.glob("github-package-*.json")
    )
    prefix_was_published_during_write = (
        len(reports_during_write) == 1
        and reports_during_write[0].read_text(encoding="utf-8")
        == serialized_report[:split_at]
    )
    try:
        result = _finish_wrapper(running)
    finally:
        running.ssh_release.touch()
        _terminate_process_group(running.process)

    reports = list(running.report_directory.glob("github-package-*.json"))
    calls = running.ssh_calls.read_text(encoding="utf-8").splitlines()
    exact_current_bug = (
        prefix_was_published_during_write
        and result.returncode == ssh_status
        and result.stderr == ""
        and len(reports) == 1
        and set(running.report_directory.iterdir()) == {reports[0]}
        and json.loads(reports[0].read_text(encoding="utf-8")) == valid_report
        and calls == ["ssh"]
    )
    if exact_current_bug:
        raise CloudPackagePartialReportPublished(
            "the package wrapper exposed a valid report prefix under its final "
            f"name before release (ssh_status={ssh_status})"
        )

    assert reports_during_write == []
    assert result.returncode == ssh_status
    assert result.stderr == ""
    assert len(reports) == 1
    assert set(running.report_directory.iterdir()) == {reports[0]}
    assert reports[0].name.startswith("github-package-")
    assert reports[0].name.endswith(".json")
    assert json.loads(reports[0].read_text(encoding="utf-8")) == valid_report
    success_count = 1 if successful else 0
    assert f"Report: {reports[0]}" in result.stdout
    assert (
        f"GitHub immutable package: {success_count}/1 passed; "
        f"success rate {float(success_count):.2%}"
    ) in result.stdout
    assert f"Expected bytes: 36393; sha256: {PACKAGE_SHA256}" in result.stdout
    assert calls == ["ssh"]
