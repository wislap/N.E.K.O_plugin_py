from __future__ import annotations

import json
import subprocess
import sys
import time
from itertools import pairwise
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
USER_TIMEOUT_SECONDS = 0.2
OUTER_WATCHDOG_SECONDS = 1.5
PROCESS_DEADLINE_TOLERANCE_SECONDS = 0.35
WATCHDOG_CLEANUP_TOLERANCE_SECONDS = 0.75
DRIP_INTERVAL_SECONDS = 0.025
MINIMUM_DRIP_SAMPLES = 10


_NETWORK_BOUNDARY_WRAPPER = r"""
import json
from pathlib import Path
import socket
import sys
import time

from scripts import check_github_network as checker


mode = sys.argv[1]
marker_path = Path(sys.argv[2])
user_timeout = float(sys.argv[3])
drip_interval = float(sys.argv[4])


def mark(event):
    with marker_path.open("a", encoding="utf-8") as marker:
        marker.write(json.dumps({"event": event, "at": time.monotonic()}) + "\n")
        marker.flush()


checker.TARGETS = (checker.Target("deadline.github.test"),)


if mode == "dns":
    def blocking_getaddrinfo(host, port, type):
        if (host, port, type) != (
            "deadline.github.test",
            443,
            socket.SOCK_STREAM,
        ):
            raise AssertionError((host, port, type))
        mark("dns-entered")
        time.sleep(30)
        raise AssertionError("blocking DNS boundary unexpectedly returned")

    checker.socket.getaddrinfo = blocking_getaddrinfo
elif mode == "body":
    class SlowBodyFile:
        def __init__(self, timeout_reader):
            self._timeout_reader = timeout_reader
            self._headers = [
                b"HTTP/1.1 200 OK\r\n",
                b"Content-Length: 1048576\r\n",
                b"Connection: close\r\n",
                b"\r\n",
            ]

        def readline(self, _limit=-1):
            if self._headers:
                return self._headers.pop(0)
            return b""

        def read(self, amount=-1):
            requested = 1 if amount is None or amount < 0 else amount
            payload = bytearray()
            for _ in range(requested):
                remaining_timeout = self._timeout_reader()
                if (
                    remaining_timeout is not None
                    and remaining_timeout < drip_interval
                ):
                    time.sleep(max(remaining_timeout, 0))
                    raise socket.timeout("simulated target deadline reached")
                time.sleep(drip_interval)
                payload.extend(b"x")
                mark("body-byte")
            return bytes(payload)

        def close(self):
            mark("body-closed")

    class FakeRawSocket:
        def __init__(self, *_args, **_kwargs):
            self.timeout = None

        def settimeout(self, timeout):
            self.timeout = timeout

        def connect(self, address):
            if address != ("192.0.2.10", 443):
                raise AssertionError(address)
            mark("tcp-connected")

        def close(self):
            mark("tcp-closed")

    class FakeTlsSocket:
        def __init__(self, timeout):
            self.timeout = timeout
            self.file = SlowBodyFile(lambda: self.timeout)

        def settimeout(self, timeout):
            self.timeout = timeout

        def sendall(self, request):
            if not request.startswith(b"GET / HTTP/1.1\r\n"):
                raise AssertionError(request)
            mark("request-sent")

        def makefile(self, mode, buffering=None):
            if mode != "rb":
                raise AssertionError((mode, buffering))
            return self.file

        def close(self):
            self.file.close()
            mark("tls-closed")

    class FakeTlsContext:
        def wrap_socket(self, raw, server_hostname):
            if server_hostname != "deadline.github.test":
                raise AssertionError(server_hostname)
            mark("tls-established")
            return FakeTlsSocket(raw.timeout)

    def fixture_getaddrinfo(host, port, type):
        if (host, port, type) != (
            "deadline.github.test",
            443,
            socket.SOCK_STREAM,
        ):
            raise AssertionError((host, port, type))
        mark("dns-returned")
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("192.0.2.10", 443),
            )
        ]

    checker.socket.getaddrinfo = fixture_getaddrinfo
    checker.socket.socket = FakeRawSocket
    checker.ssl.create_default_context = FakeTlsContext
else:
    raise AssertionError(mode)


raise SystemExit(checker.main([
    "--rounds", "1",
    "--timeout", str(user_timeout),
    "--workers", "1",
    "--doh", "off",
    "--json",
]))
"""


def _read_markers(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize(
    ("mode", "expected_stage"),
    (("dns", "dns"), ("body", "http")),
    ids=("blocking-system-dns", "continuous-http-body-drip"),
)
def test_cli_timeout_bounds_the_complete_target_round(
    tmp_path: Path,
    mode: str,
    expected_stage: str,
) -> None:
    """One target round cannot outlive the user timeout at any network stage."""
    marker_path = tmp_path / f"{mode}.jsonl"
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _NETWORK_BOUNDARY_WRAPPER,
            mode,
            str(marker_path),
            str(USER_TIMEOUT_SECONDS),
            str(DRIP_INTERVAL_SECONDS),
        ],
        cwd=ROOT_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    timed_out: subprocess.TimeoutExpired | None = None
    stdout = ""
    stderr = ""
    started = time.monotonic()
    try:
        stdout, stderr = process.communicate(timeout=OUTER_WATCHDOG_SECONDS)
    except subprocess.TimeoutExpired as error:
        timed_out = error
    finally:
        if process.poll() is None:
            process.kill()
            stdout, stderr = process.communicate(timeout=5)
    finished_at = time.monotonic()
    elapsed = finished_at - started

    assert process.poll() is not None, "network checker subprocess leaked"
    assert elapsed < OUTER_WATCHDOG_SECONDS + WATCHDOG_CLEANUP_TOLERANCE_SECONDS
    markers = _read_markers(marker_path)
    marker_events = [item["event"] for item in markers]

    if timed_out is not None:
        assert timed_out.stdout in {None, "", b""}
        assert timed_out.stderr in {None, "", b""}
        assert stdout == ""
        assert stderr == ""
        if mode == "dns":
            assert marker_events == ["dns-entered"]
        else:
            assert marker_events[:4] == [
                "dns-returned",
                "tcp-connected",
                "tls-established",
                "request-sent",
            ]
            assert marker_events[4:]
            assert all(event == "body-byte" for event in marker_events[4:])
            body_samples = [
                float(item["at"])
                for item in markers
                if item["event"] == "body-byte"
            ]
            assert len(body_samples) >= MINIMUM_DRIP_SAMPLES
            assert all(
                0 < later - earlier < USER_TIMEOUT_SECONDS
                for earlier, later in pairwise(body_samples)
            )
        pytest.xfail(
            "#62 the network checker lets one target round outlive --timeout at "
            f"the {expected_stage} stage"
        )

    expected_returncode = {"dns": 10, "body": 13}[mode]
    expected_exit_meaning = {"dns": "dns failure", "body": "http failure"}[mode]
    assert process.returncode == expected_returncode, (stdout, stderr)
    assert stderr == ""
    assert markers, "the public probe never reached its network boundary"
    network_elapsed = finished_at - float(markers[0]["at"])
    assert network_elapsed <= (
        USER_TIMEOUT_SECONDS + PROCESS_DEADLINE_TOLERANCE_SECONDS
    )
    report = json.loads(stdout)
    assert report["exit_code"] == process.returncode
    assert report["exit_meaning"] == expected_exit_meaning
    assert report["summary"] == {
        "attempts": 1,
        "successes": 0,
        "failures": 1,
        "failure_rate": 1.0,
        "failures_by_stage": {expected_stage: 1},
        "hosts": {
            "deadline.github.test": {
                "attempts": 1,
                "successes": 0,
                "failures": 1,
                "failure_rate": 1.0,
            }
        },
        "max_failure_rate": 0.0,
    }
    assert len(report["results"]) == 1
    result = report["results"][0]
    assert result["host"] == "deadline.github.test"
    assert result["round"] == 1
    assert result["ok"] is False
    assert result["stage"] == expected_stage
    assert result["error"]
    assert result["timings_ms"]["total"] <= (
        USER_TIMEOUT_SECONDS + PROCESS_DEADLINE_TOLERANCE_SECONDS
    ) * 1000
