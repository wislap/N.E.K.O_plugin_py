from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from pathlib import Path
from typing import Iterator

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
CHECKER = ROOT_DIR / "scripts" / "check_github_package.py"
PACKAGE_SIZE = 1_000_000
PACKAGE_SHA256 = "1b977e9f84f1b26b6ed7f68b0498faee2385ea4125bd29adce4a7d9106ba3134"
ROUNDS = 2
SOCKET_TIMEOUT_SECONDS = 0.5
DRIP_INTERVAL_SECONDS = 0.02
PER_ROUND_DEADLINE_TOLERANCE_SECONDS = 0.4
PROCESS_STARTUP_TOLERANCE_SECONDS = 0.75
PER_ROUND_TOTAL_BUDGET_SECONDS = (
    SOCKET_TIMEOUT_SECONDS + PER_ROUND_DEADLINE_TOLERANCE_SECONDS
)
OVERALL_PROCESS_BUDGET_SECONDS = (
    ROUNDS * PER_ROUND_TOTAL_BUDGET_SECONDS + PROCESS_STARTUP_TOLERANCE_SECONDS
)
HANDLER_IDLE_TIMEOUT_SECONDS = 1.0
MINIMUM_DRIP_SAMPLES = 10


class PackageProbeExceededTotalDeadline(AssertionError):
    """The CLI stayed alive because a slow drip kept resetting socket timeout."""


class DripPackageServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
    ) -> None:
        super().__init__(server_address, handler_class)
        self.stop_dripping = threading.Event()
        self.state_changed = threading.Condition()
        self.request_count = 0
        self.active_responses = 0
        self.byte_sent_at: list[float] = []

    def begin_response(self) -> None:
        with self.state_changed:
            self.request_count += 1
            self.active_responses += 1
            self.state_changed.notify_all()

    def end_response(self) -> None:
        with self.state_changed:
            self.active_responses -= 1
            self.state_changed.notify_all()

    def record_byte(self) -> None:
        with self.state_changed:
            self.byte_sent_at.append(time.monotonic())

    def response_state(self) -> tuple[int, int, tuple[float, ...], float]:
        with self.state_changed:
            return (
                self.request_count,
                self.active_responses,
                tuple(self.byte_sent_at),
                time.monotonic(),
            )

    def wait_until_idle(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self.state_changed:
            while self.active_responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.state_changed.wait(remaining)
        return True


@contextmanager
def drip_package_server() -> Iterator[tuple[DripPackageServer, str]]:
    class Handler(BaseHTTPRequestHandler):
        server: DripPackageServer

        def do_GET(self) -> None:
            if self.path != "/asset.neko-plugin":
                self.send_response(404)
                self.end_headers()
                return

            self.server.begin_response()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(PACKAGE_SIZE))
                self.end_headers()
                while not self.server.stop_dripping.wait(DRIP_INTERVAL_SECONDS):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    self.server.record_byte()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                self.server.end_response()

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = DripPackageServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/asset.neko-plugin"
    finally:
        server.stop_dripping.set()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        assert not server_thread.is_alive(), "package test HTTP server did not stop"
        assert server.wait_until_idle(timeout=5), "package response handler leaked"


def direct_connection_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for variable in (
        "ALL_PROXY",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "all_proxy",
        "https_proxy",
        "http_proxy",
    ):
        environment.pop(variable, None)
    environment["NO_PROXY"] = "127.0.0.1,localhost"
    environment["no_proxy"] = "127.0.0.1,localhost"
    return environment


def checker_command(url: str) -> list[str]:
    return [
        sys.executable,
        str(CHECKER),
        "--url",
        url,
        "--expected-size",
        str(PACKAGE_SIZE),
        "--expected-sha256",
        PACKAGE_SHA256,
        "--rounds",
        str(ROUNDS),
        "--timeout",
        str(SOCKET_TIMEOUT_SECONDS),
        "--json",
    ]


@pytest.mark.xfail(
    strict=True,
    raises=PackageProbeExceededTotalDeadline,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#57: the package probe has no "
        "wall-clock download deadline"
    ),
)
def test_checker_applies_a_total_deadline_to_each_slow_drip_round() -> None:
    process: subprocess.Popen[str] | None = None
    timed_out: subprocess.TimeoutExpired | None = None
    state_at_process_deadline: tuple[
        int, int, tuple[float, ...], float
    ] | None = None
    stdout = ""
    stderr = ""
    with drip_package_server() as (server, url):
        started = time.monotonic()
        process = subprocess.Popen(
            checker_command(url),
            cwd=ROOT_DIR,
            env=direct_connection_environment(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout, stderr = process.communicate(
                timeout=OVERALL_PROCESS_BUDGET_SECONDS
            )
        except subprocess.TimeoutExpired as error:
            timed_out = error
            state_at_process_deadline = server.response_state()
        finally:
            if process.poll() is None:
                process.kill()
                stdout, stderr = process.communicate(timeout=5)
        elapsed = time.monotonic() - started
        handler_became_idle = server.wait_until_idle(
            timeout=HANDLER_IDLE_TIMEOUT_SECONDS
        )
        assert handler_became_idle, (
            "package response handler did not close its client connection before "
            "server teardown"
        )

    assert process.poll() is not None, "package checker process leaked"
    if timed_out is not None:
        assert state_at_process_deadline is not None
        request_count, active_responses, byte_sent_at, observed_at = (
            state_at_process_deadline
        )
        assert request_count == 1
        assert active_responses == 1
        assert len(byte_sent_at) >= MINIMUM_DRIP_SAMPLES
        inter_byte_gaps = [later - earlier for earlier, later in pairwise(byte_sent_at)]
        assert inter_byte_gaps
        assert all(0 < gap < SOCKET_TIMEOUT_SECONDS for gap in inter_byte_gaps)
        assert 0 <= observed_at - byte_sent_at[-1] < SOCKET_TIMEOUT_SECONDS
        assert timed_out.stdout in {None, "", b""}
        assert timed_out.stderr in {None, "", b""}
        assert stdout == ""
        assert stderr == ""
        raise PackageProbeExceededTotalDeadline(
            "slow-drip response kept the first round active beyond the complete "
            f"{OVERALL_PROCESS_BUDGET_SECONDS:.2f} second budget"
        ) from timed_out

    assert process.returncode == 10, stderr
    assert stderr == ""
    assert elapsed < OVERALL_PROCESS_BUDGET_SECONDS
    assert server.request_count == ROUNDS

    report = json.loads(stdout)
    assert report["asset"] == {
        "expected_sha256": PACKAGE_SHA256,
        "expected_size": PACKAGE_SIZE,
        "url": url,
    }
    assert report["summary"] == {
        "attempt_count": ROUNDS,
        "failure_count": ROUNDS,
        "failure_stages": ["network"],
        "success_count": 0,
        "success_rate": 0.0,
    }
    assert [attempt["round"] for attempt in report["attempts"]] == [1, 2]
    for attempt in report["attempts"]:
        assert set(attempt) == {
            "bytes_read",
            "error",
            "final_url",
            "ok",
            "redirects",
            "round",
            "sha256",
            "source_url",
            "stage",
            "status",
            "total_ms",
        }
        assert attempt["ok"] is False
        assert attempt["stage"] == "network"
        assert isinstance(attempt["error"], str) and attempt["error"]
        assert attempt["source_url"] == url
        assert attempt["final_url"] in {None, url}
        assert attempt["status"] in {None, 200}
        assert isinstance(attempt["bytes_read"], int)
        assert attempt["bytes_read"] >= 0
        assert attempt["sha256"] is None or isinstance(attempt["sha256"], str)
        assert (
            attempt["total_ms"]
            <= PER_ROUND_TOTAL_BUDGET_SECONDS * 1000
        )
