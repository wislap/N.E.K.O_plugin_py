from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGE_WRAPPER = ROOT_DIR / "scripts" / "test_cloud_github_package.sh"
PROCESS_WATCHDOG_SECONDS = 5
PACKAGE_SHA256 = "4a374de2d6b9ce3e65698fb522e286e91bbd81890f18d6d90f064b267a95f839"


class CloudPackageWrapperLeftOrphanedTransport(AssertionError):
    """The canceled package wrapper exited while SSH remained alive."""


def _write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _wait_for_text(path: Path, expected: str) -> None:
    deadline = time.monotonic() + PROCESS_WATCHDOG_SECONDS
    while time.monotonic() < deadline:
        if path.exists() and path.read_text(encoding="utf-8") == expected:
            return
        time.sleep(0.005)
    raise AssertionError(f"{path} did not contain {expected!r} within the watchdog")


def _process_state(process_id: int) -> str | None:
    try:
        fields = (
            Path(f"/proc/{process_id}/stat")
            .read_text(encoding="utf-8")
            .rsplit(") ", 1)[1]
            .split()
        )
    except FileNotFoundError:
        return None
    return fields[0]


def _process_is_running(process_id: int) -> bool:
    state = _process_state(process_id)
    return state is not None and state != "Z"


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


def _wait_for_wrapper_exit(process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + PROCESS_WATCHDOG_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return
        time.sleep(0.005)
    raise AssertionError("cloud package wrapper did not exit within the watchdog")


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
    deadline = time.monotonic() + PROCESS_WATCHDOG_SECONDS
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.005)
    if process.poll() is None:
        raise AssertionError("package wrapper was not reaped after group cleanup")
    try:
        process.communicate(timeout=0.2)
    except subprocess.TimeoutExpired as error:
        raise AssertionError(
            "package wrapper pipes remained open after group cleanup"
        ) from error


def _install_fake_transport(binary_directory: Path) -> None:
    _write_executable(
        binary_directory / "date",
        """#!/bin/sh
printf '20260806T120000Z\n'
""",
    )
    _write_executable(
        binary_directory / "ssh",
        f"""#!/bin/sh
trap 'printf terminated > "$FAKE_SSH_TERMINATED"; exit 143' TERM INT HUP
printf '%s' "$$" > "$FAKE_SSH_PID"
cat >/dev/null
printf '{{"asset":{{"expected_size":36393,"expected_sha256":"{PACKAGE_SHA256}"}}'
printf ready > "$FAKE_SSH_READY"
while [ ! -e "$FAKE_SSH_RELEASE" ]; do
  sleep 0.01
done
if [ "${{FAKE_SSH_STATUS:-0}}" -eq 0 ]; then
  printf ',"summary":{{"attempt_count":1,"success_count":1,"failure_count":0,"success_rate":1.0,"failure_stages":[]}},"attempts":[{{"round":1,"stage":"ok","status":200,"bytes_read":36393,"total_ms":1.0,"redirects":1}}]}}'
else
  printf ',"summary":{{"attempt_count":1,"success_count":0,"failure_count":1,"success_rate":0.0,"failure_stages":["network"]}},"attempts":[{{"round":1,"stage":"network","status":null,"bytes_read":0,"total_ms":30000.0,"redirects":0}}]}}'
fi
exit "${{FAKE_SSH_STATUS:-0}}"
""",
    )


def _start_wrapper(
    *,
    binary_directory: Path,
    report_directory: Path,
    child_pid_file: Path,
    child_ready: Path,
    child_release: Path,
    child_terminated: Path,
    ssh_status: int = 0,
) -> subprocess.Popen[str]:
    environment = {
        **os.environ,
        "PATH": f"{binary_directory}{os.pathsep}{os.environ['PATH']}",
        "MARKET_NETWORK_SSH_TARGET": "probe@example.invalid",
        "MARKET_NETWORK_REPORT_DIR": str(report_directory),
        "FAKE_SSH_PID": str(child_pid_file),
        "FAKE_SSH_READY": str(child_ready),
        "FAKE_SSH_RELEASE": str(child_release),
        "FAKE_SSH_TERMINATED": str(child_terminated),
        "FAKE_SSH_STATUS": str(ssh_status),
    }
    return subprocess.Popen(
        [str(PACKAGE_WRAPPER)],
        cwd=ROOT_DIR,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


@pytest.mark.xfail(
    strict=True,
    raises=CloudPackageWrapperLeftOrphanedTransport,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#70: SIGTERM kills the cloud "
        "package wrapper but leaves SSH alive with parent pipes open"
    ),
)
def test_sigterm_stops_package_ssh_and_prevents_post_cancel_report(
    tmp_path: Path,
) -> None:
    if os.name != "posix" or not Path("/proc").is_dir():
        pytest.skip("the cloud package signal test requires Linux process groups")
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    child_pid_file = tmp_path / "ssh.pid"
    child_ready = tmp_path / "ssh.ready"
    child_release = tmp_path / "ssh.release"
    child_terminated = tmp_path / "ssh.terminated"
    report_directory = tmp_path / "reports"
    _install_fake_transport(binary_directory)
    wrapper: subprocess.Popen[str] | None = None

    try:
        wrapper = _start_wrapper(
            binary_directory=binary_directory,
            report_directory=report_directory,
            child_pid_file=child_pid_file,
            child_ready=child_ready,
            child_release=child_release,
            child_terminated=child_terminated,
        )
        _wait_for_text(child_ready, "ready")
        child_pid = int(child_pid_file.read_text(encoding="utf-8"))

        wrapper.send_signal(signal.SIGTERM)
        _wait_for_wrapper_exit(wrapper)
        orphaned_transport = _process_is_running(child_pid)
        termination_was_propagated = child_terminated.exists()
        partial_reports = list(report_directory.glob("github-package-*.json"))
        partial_report_path = partial_reports[0] if len(partial_reports) == 1 else None
        partial_report = (
            partial_report_path.read_text(encoding="utf-8")
            if partial_report_path is not None
            else None
        )

        try:
            wrapper_stdout, wrapper_stderr = wrapper.communicate(timeout=0.2)
            pipes_lacked_eof = False
        except subprocess.TimeoutExpired:
            wrapper_stdout = ""
            wrapper_stderr = ""
            pipes_lacked_eof = True

        child_release.touch()
        if pipes_lacked_eof:
            wrapper_stdout, wrapper_stderr = wrapper.communicate(
                timeout=PROCESS_WATCHDOG_SECONDS
            )

        published_reports = list(report_directory.glob("github-package-*.json"))
        report_completed_after_release = False
        if (
            partial_report_path is not None
            and partial_report is not None
            and partial_report_path in published_reports
        ):
            completed_report = partial_report_path.read_text(encoding="utf-8")
            try:
                json.loads(completed_report)
            except json.JSONDecodeError:
                pass
            else:
                report_completed_after_release = completed_report.startswith(
                    partial_report
                ) and len(completed_report) > len(partial_report)

        exact_current_bug = (
            wrapper.returncode in {-signal.SIGTERM, 128 + signal.SIGTERM}
            and orphaned_transport
            and not termination_was_propagated
            and pipes_lacked_eof
        )
        if exact_current_bug:
            raise CloudPackageWrapperLeftOrphanedTransport(
                "SIGTERM ended only the package wrapper while SSH remained alive "
                "without receiving the signal and kept a parent pipe open; "
                f"completed_report_after_release={report_completed_after_release}"
            )

        assert wrapper.returncode in {-signal.SIGTERM, 128 + signal.SIGTERM}, (
            wrapper_stdout,
            wrapper_stderr,
        )
        assert not orphaned_transport
        assert termination_was_propagated
        assert not pipes_lacked_eof
        assert list(report_directory.iterdir()) == []
    finally:
        child_release.touch()
        if wrapper is not None:
            _terminate_process_group(wrapper)


@pytest.mark.parametrize(
    ("ssh_status", "success_count", "success_rate", "stage"),
    [
        pytest.param(0, 1, 1.0, "ok", id="success"),
        pytest.param(14, 0, 0.0, "network", id="unstable"),
    ],
)
def test_completed_package_transport_publishes_one_report_and_preserves_status(
    tmp_path: Path,
    ssh_status: int,
    success_count: int,
    success_rate: float,
    stage: str,
) -> None:
    if os.name != "posix" or not Path("/proc").is_dir():
        pytest.skip("the cloud package signal test requires Linux process groups")
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    child_pid_file = tmp_path / "ssh.pid"
    child_ready = tmp_path / "ssh.ready"
    child_release = tmp_path / "ssh.release"
    child_terminated = tmp_path / "ssh.terminated"
    report_directory = tmp_path / "reports"
    _install_fake_transport(binary_directory)
    child_release.touch()
    wrapper: subprocess.Popen[str] | None = None

    try:
        wrapper = _start_wrapper(
            binary_directory=binary_directory,
            report_directory=report_directory,
            child_pid_file=child_pid_file,
            child_ready=child_ready,
            child_release=child_release,
            child_terminated=child_terminated,
            ssh_status=ssh_status,
        )
        stdout, stderr = wrapper.communicate(timeout=PROCESS_WATCHDOG_SECONDS)

        assert wrapper.returncode == ssh_status
        assert stderr == ""
        reports = list(report_directory.glob("github-package-*.json"))
        assert len(reports) == 1
        assert set(report_directory.iterdir()) == {reports[0]}
        assert reports[0].name.startswith("github-package-")
        assert reports[0].name.endswith(".json")
        report = json.loads(reports[0].read_text(encoding="utf-8"))
        assert report["asset"] == {
            "expected_size": 36393,
            "expected_sha256": PACKAGE_SHA256,
        }
        assert report["summary"] == {
            "attempt_count": 1,
            "success_count": success_count,
            "failure_count": 1 - success_count,
            "success_rate": success_rate,
            "failure_stages": [] if success_count else ["network"],
        }
        assert report["attempts"][0]["stage"] == stage
        assert f"Report: {reports[0]}" in stdout
        assert (
            f"GitHub immutable package: {success_count}/1 passed; "
            f"success rate {success_rate:.2%}"
        ) in stdout
        assert f"Expected bytes: 36393; sha256: {PACKAGE_SHA256}" in stdout
        assert child_ready.read_text(encoding="utf-8") == "ready"
        assert not child_terminated.exists()
    finally:
        child_release.touch()
        if wrapper is not None:
            _terminate_process_group(wrapper)
