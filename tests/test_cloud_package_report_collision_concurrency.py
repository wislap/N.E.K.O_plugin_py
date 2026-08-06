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
PROCESS_WATCHDOG_SECONDS = 5
PACKAGE_SHA256 = "4a374de2d6b9ce3e65698fb522e286e91bbd81890f18d6d90f064b267a95f839"
EXPECTED_REPORT_FILENAME = "github-package-20260806T120000Z.json"


class CloudPackageConcurrentReportCollision(AssertionError):
    """GitHub #41's exact same-second last-writer-wins package report."""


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


def _wait_for_paths(paths: tuple[Path, ...]) -> None:
    deadline = time.monotonic() + PROCESS_WATCHDOG_SECONDS
    while time.monotonic() < deadline:
        if all(path.exists() for path in paths):
            return
        time.sleep(0.005)
    missing = [str(path) for path in paths if not path.exists()]
    raise AssertionError(f"concurrent SSH barrier was not reached: {missing}")


def _report(run_id: str) -> dict:
    return {
        "run_id": run_id,
        "asset": {
            "expected_size": 36393,
            "expected_sha256": PACKAGE_SHA256,
        },
        "summary": {
            "attempt_count": 1,
            "success_count": 1,
            "failure_count": 0,
            "success_rate": 1.0,
            "failure_stages": [],
        },
        "attempts": [
            {
                "round": 1,
                "stage": "ok",
                "status": 200,
                "bytes_read": 36393,
                "total_ms": 1.0,
                "redirects": 1,
            }
        ],
    }


@dataclass(frozen=True)
class _RunningWrapper:
    run_id: str
    expected_report: dict
    expected_status: int
    process: subprocess.Popen[str]
    ready_path: Path
    release_path: Path


def _install_external_boundaries(binary_directory: Path) -> None:
    _write_executable(
        binary_directory / "date",
        """#!/bin/sh
printf '20260806T120000Z\n'
""",
    )
    _write_executable(
        binary_directory / "ssh",
        """#!/bin/sh
cat >/dev/null
printf '%s\n' "$FAKE_RUN_ID" >> "$FAKE_SSH_CALLS"
printf ready > "$FAKE_READY_PATH"
while [ ! -e "$FAKE_RELEASE_PATH" ]; do
  sleep 0.01
done
printf '%s' "$FAKE_SSH_REPORT"
exit "$FAKE_SSH_STATUS"
""",
    )


def _start_wrapper(
    *,
    binary_directory: Path,
    report_directory: Path,
    barrier_directory: Path,
    ssh_calls: Path,
    run_id: str,
    report: dict,
    status: int,
) -> _RunningWrapper:
    ready_path = barrier_directory / f"{run_id}.ready"
    release_path = barrier_directory / f"{run_id}.release"
    environment = {
        **os.environ,
        "PATH": f"{binary_directory}{os.pathsep}{os.environ['PATH']}",
        "MARKET_NETWORK_SSH_TARGET": "probe@example.invalid",
        "MARKET_NETWORK_REPORT_DIR": str(report_directory),
        "FAKE_RUN_ID": run_id,
        "FAKE_SSH_REPORT": json.dumps(report, sort_keys=True),
        "FAKE_SSH_STATUS": str(status),
        "FAKE_SSH_CALLS": str(ssh_calls),
        "FAKE_READY_PATH": str(ready_path),
        "FAKE_RELEASE_PATH": str(release_path),
    }
    process: subprocess.Popen[str] = subprocess.Popen(
        [str(PACKAGE_WRAPPER)],
        cwd=ROOT_DIR,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    return _RunningWrapper(
        run_id=run_id,
        expected_report=report,
        expected_status=status,
        process=process,
        ready_path=ready_path,
        release_path=release_path,
    )


def _finish_wrapper(running: _RunningWrapper) -> subprocess.CompletedProcess[str]:
    running.release_path.touch()
    try:
        stdout, stderr = running.process.communicate(
            timeout=PROCESS_WATCHDOG_SECONDS
        )
    except subprocess.TimeoutExpired as error:
        _terminate_process_group(running.process)
        raise AssertionError(
            f"package wrapper {running.run_id} exceeded its watchdog"
        ) from error
    return subprocess.CompletedProcess(
        running.process.args,
        running.process.returncode,
        stdout,
        stderr,
    )


def _stdout_report_path(result: subprocess.CompletedProcess[str]) -> Path:
    report_lines = [
        line.removeprefix("Report: ")
        for line in result.stdout.splitlines()
        if line.startswith("Report: ")
    ]
    assert len(report_lines) == 1, result.stdout
    return Path(report_lines[0])


def _expected_stdout(report_path: Path) -> str:
    return (
        f"Report: {report_path}\n"
        "GitHub immutable package: 1/1 passed; success rate 100.00%\n"
        f"Expected bytes: 36393; sha256: {PACKAGE_SHA256}\n"
        "- round 1: ok; HTTP 200; 36393 bytes; 1.00 ms; redirects=1\n"
    )


def _cleanup_wrappers(running: list[_RunningWrapper]) -> None:
    for item in running:
        item.release_path.touch()
    cleanup_errors: list[Exception] = []
    for item in running:
        try:
            _terminate_process_group(item.process)
        except (AssertionError, OSError) as error:
            cleanup_errors.append(error)
    if cleanup_errors:
        raise cleanup_errors[0]


@pytest.mark.xfail(
    strict=True,
    raises=CloudPackageConcurrentReportCollision,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#41: concurrent package wrappers "
        "started in one second overwrite the same final report path"
    ),
)
def test_concurrent_package_wrappers_publish_distinct_same_second_reports(
    tmp_path: Path,
) -> None:
    if os.name != "posix" or not Path("/proc").is_dir():
        pytest.skip("the package wrapper concurrency test requires Linux process groups")

    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    report_directory = tmp_path / "reports"
    barrier_directory = tmp_path / "barrier"
    barrier_directory.mkdir()
    ssh_calls = tmp_path / "ssh-calls.txt"
    _install_external_boundaries(binary_directory)

    first_report = _report("alpha")
    second_report = _report("bravo")
    assert len(json.dumps(first_report, sort_keys=True)) == len(
        json.dumps(second_report, sort_keys=True)
    )

    running: list[_RunningWrapper] = []
    try:
        first = _start_wrapper(
            binary_directory=binary_directory,
            report_directory=report_directory,
            barrier_directory=barrier_directory,
            ssh_calls=ssh_calls,
            run_id="alpha",
            report=first_report,
            status=0,
        )
        running.append(first)
        second = _start_wrapper(
            binary_directory=binary_directory,
            report_directory=report_directory,
            barrier_directory=barrier_directory,
            ssh_calls=ssh_calls,
            run_id="bravo",
            report=second_report,
            status=14,
        )
        running.append(second)
        _wait_for_paths((first.ready_path, second.ready_path))
        assert first.process.poll() is None
        assert second.process.poll() is None

        first_result = _finish_wrapper(first)
        second_result = _finish_wrapper(second)
    finally:
        _cleanup_wrappers(running)

    assert first_result.returncode == first.expected_status
    assert second_result.returncode == second.expected_status
    assert first_result.stderr == second_result.stderr == ""
    assert sorted(ssh_calls.read_text(encoding="utf-8").splitlines()) == [
        "alpha",
        "bravo",
    ]

    first_path = _stdout_report_path(first_result)
    second_path = _stdout_report_path(second_result)
    expected_collision_path = report_directory / EXPECTED_REPORT_FILENAME
    reports = sorted(report_directory.glob("github-package-*.json"))
    saved_payloads = [
        json.loads(path.read_text(encoding="utf-8")) for path in reports
    ]
    exact_current_bug = (
        first_path == second_path == expected_collision_path
        and first_result.stdout == _expected_stdout(expected_collision_path)
        and second_result.stdout == _expected_stdout(expected_collision_path)
        and len(reports) == 1
        and reports[0] == first_path
        and saved_payloads == [second_report]
        and set(report_directory.iterdir()) == {reports[0]}
    )
    if exact_current_bug:
        raise CloudPackageConcurrentReportCollision(
            "both overlapping wrappers published the same second-resolution path; "
            "the second complete JSON exactly replaced the first"
        )

    assert first_path != second_path
    assert first_path.parent == second_path.parent == report_directory
    assert first_result.stdout == _expected_stdout(first_path)
    assert second_result.stdout == _expected_stdout(second_path)
    assert len(reports) == 2
    assert set(report_directory.iterdir()) == set(reports)
    assert {first_path, second_path} == set(reports)
    assert json.loads(first_path.read_text(encoding="utf-8")) == first_report
    assert json.loads(second_path.read_text(encoding="utf-8")) == second_report
    assert {
        json.dumps(payload, sort_keys=True) for payload in saved_payloads
    } == {
        json.dumps(first_report, sort_keys=True),
        json.dumps(second_report, sort_keys=True),
    }
