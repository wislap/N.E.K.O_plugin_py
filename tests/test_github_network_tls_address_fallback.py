from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
FIXTURE_HOST = "fallback.github.test"
BAD_IPV6 = "2001:db8::20"
HEALTHY_IPV4 = "192.0.2.20"
HTTP_BODY = b"fallback-ok\n"
PROCESS_WATCHDOG_SECONDS = 5
TARGET_TIMEOUT_SECONDS = 0.25
SLOW_STAGE_SECONDS = 0.18
DEADLINE_TOLERANCE_SECONDS = 0.12


class NetworkTlsFallbackExpectedFailure(AssertionError):
    """Base class for an exact, issue-backed network fallback defect."""


class NetworkTlsAddressFallbackMissing(NetworkTlsFallbackExpectedFailure):
    """The probe stopped after the first TCP-reachable address failed TLS."""


class NetworkFallbackDeadlineReset(NetworkTlsFallbackExpectedFailure):
    """Each fallback address received a fresh timeout instead of remaining time."""


_NETWORK_BOUNDARY_WRAPPER = r"""
import json
from pathlib import Path
import socket
import ssl
import sys
import time

from scripts import check_github_network as checker


marker_path = Path(sys.argv[1])
mode = sys.argv[2]
fixture_host = "fallback.github.test"
bad_ipv6 = "2001:db8::20"
healthy_ipv4 = "192.0.2.20"
http_body = b"fallback-ok\n"
slow_stage_seconds = 0.18

if mode not in {"fallback", "all-tls-fail", "deadline"}:
    raise AssertionError(mode)


def mark(event, **details):
    with marker_path.open("a", encoding="utf-8") as marker:
        marker.write(json.dumps({"event": event, **details}, sort_keys=True) + "\n")
        marker.flush()


checker.TARGETS = (checker.Target(fixture_host),)


def fixture_getaddrinfo(host, port, type):
    if (host, port, type) != (fixture_host, 443, socket.SOCK_STREAM):
        raise AssertionError((host, port, type))
    mark("dns-answer", addresses=[bad_ipv6, healthy_ipv4])
    return [
        (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            (bad_ipv6, 443, 0, 0),
        ),
        (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            (healthy_ipv4, 443),
        ),
    ]


class FakeRawSocket:
    def __init__(self, family, socktype, *_args, **_kwargs):
        if socktype != socket.SOCK_STREAM:
            raise AssertionError(socktype)
        self.family = family
        self.remote_ip = None
        self.timeout = None
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout
        mark("socket-timeout", remote_ip=self.remote_ip, timeout=timeout)

    def connect(self, address):
        remote_ip = address[0]
        expected_family = (
            socket.AF_INET6 if remote_ip == bad_ipv6 else socket.AF_INET
        )
        if self.family != expected_family or remote_ip not in {bad_ipv6, healthy_ipv4}:
            raise AssertionError((self.family, address))
        self.remote_ip = remote_ip
        mark("tcp-connect", remote_ip=remote_ip)

    def close(self):
        if self.closed:
            raise AssertionError(f"raw socket closed twice: {self.remote_ip}")
        self.closed = True
        mark("raw-close", remote_ip=self.remote_ip)


class FakeHttpFile:
    def __init__(self, timeout_reader, remote_ip):
        self.timeout_reader = timeout_reader
        self.remote_ip = remote_ip
        self.headers = [
            b"HTTP/1.1 200 OK\r\n",
            f"Content-Length: {len(http_body)}\r\n".encode("ascii"),
            b"Connection: close\r\n",
            b"\r\n",
        ]

    def readline(self, _limit=-1):
        if self.headers:
            return self.headers.pop(0)
        return b""

    def read(self, amount=-1):
        if mode == "deadline":
            timeout = self.timeout_reader()
            mark("http-body-read", remote_ip=self.remote_ip, timeout=timeout)
            if timeout is not None and timeout < slow_stage_seconds:
                time.sleep(max(timeout, 0))
                raise socket.timeout("shared target deadline reached in HTTP body")
            time.sleep(slow_stage_seconds)
        if amount is None or amount < 0:
            return http_body
        return http_body[:amount]

    def close(self):
        mark("http-file-close", remote_ip=self.remote_ip)


class FakeTlsSocket:
    def __init__(self, raw):
        self.raw = raw
        self.timeout = raw.timeout
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout
        mark("tls-timeout", remote_ip=self.raw.remote_ip, timeout=timeout)

    def sendall(self, request):
        if not request.startswith(b"GET / HTTP/1.1\r\n"):
            raise AssertionError(request)
        if f"Host: {fixture_host}\r\n".encode("ascii") not in request:
            raise AssertionError(request)
        mark("http-request", remote_ip=self.raw.remote_ip)

    def makefile(self, mode, buffering=None):
        if mode != "rb":
            raise AssertionError((mode, buffering))
        return FakeHttpFile(lambda: self.timeout, self.raw.remote_ip)

    def close(self):
        if self.closed:
            raise AssertionError(f"TLS socket closed twice: {self.raw.remote_ip}")
        self.closed = True
        mark("tls-close", remote_ip=self.raw.remote_ip)
        self.raw.close()


class FakeTlsContext:
    def wrap_socket(self, raw, server_hostname, **_kwargs):
        mark(
            "tls-handshake",
            remote_ip=raw.remote_ip,
            server_hostname=server_hostname,
        )
        if server_hostname != fixture_host:
            raise AssertionError(server_hostname)
        if raw.remote_ip == bad_ipv6:
            if mode == "deadline":
                time.sleep(slow_stage_seconds)
            raise ssl.SSLError(
                "simulated certificate mismatch on TCP-reachable IPv6"
            )
        if raw.remote_ip != healthy_ipv4:
            raise AssertionError(raw.remote_ip)
        if mode == "all-tls-fail":
            raise ssl.SSLError(
                "simulated certificate mismatch on TCP-reachable IPv4"
            )
        return FakeTlsSocket(raw)


checker.socket.getaddrinfo = fixture_getaddrinfo
checker.socket.socket = FakeRawSocket
checker.ssl.create_default_context = FakeTlsContext

exit_code = checker.main([
    "--rounds", "1",
    "--timeout", "0.25",
    "--workers", "1",
    "--doh", "off",
    "--max-failure-rate", "0",
    "--json",
])
mark("cli-return", exit_code=exit_code)
raise SystemExit(exit_code)
"""


def _read_markers(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _event_values(markers: list[dict[str, Any]], event: str, field: str) -> list[Any]:
    return [marker[field] for marker in markers if marker["event"] == event]


def _assert_nonnegative_timings(
    timings: dict[str, float | None], *, expect_ttfb: bool
) -> None:
    expected_keys = {"dns", "connect", "tls", "ttfb", "total"}
    assert set(timings) == expected_keys
    for stage in ("dns", "connect", "tls", "total"):
        assert isinstance(timings[stage], (int, float))
        assert timings[stage] >= 0
    if expect_ttfb:
        assert isinstance(timings["ttfb"], (int, float))
        assert timings["ttfb"] >= 0
    else:
        assert timings["ttfb"] is None


def _run_cli_fixture(
    tmp_path: Path,
    mode: str,
) -> tuple[
    subprocess.CompletedProcess[str], dict[str, Any], list[dict[str, Any]], float
]:
    marker_path = tmp_path / f"{mode}-address-attempts.jsonl"
    started = time.monotonic()
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _NETWORK_BOUNDARY_WRAPPER,
            str(marker_path),
            mode,
        ],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=PROCESS_WATCHDOG_SECONDS,
        check=False,
    )
    elapsed = time.monotonic() - started
    assert result.stderr == ""
    report = json.loads(result.stdout)
    markers = _read_markers(marker_path)
    assert markers, "the CLI subprocess did not reach the fake network boundary"
    return result, report, markers, elapsed


@pytest.mark.xfail(
    strict=True,
    raises=NetworkTlsAddressFallbackMissing,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#65: the GitHub network probe "
        "does not retry another A/AAAA address after TLS fails"
    ),
)
def test_cli_falls_back_after_tls_failure_on_a_tcp_reachable_address(
    tmp_path: Path,
) -> None:
    """Address fallback is distinct from #62's complete-round timeout."""
    result, report, markers, _elapsed = _run_cli_fixture(tmp_path, "fallback")

    tcp_attempts = _event_values(markers, "tcp-connect", "remote_ip")
    tls_attempts = _event_values(markers, "tls-handshake", "remote_ip")
    sni_names = _event_values(markers, "tls-handshake", "server_hostname")
    raw_closes = _event_values(markers, "raw-close", "remote_ip")
    tls_closes = _event_values(markers, "tls-close", "remote_ip")
    http_requests = _event_values(markers, "http-request", "remote_ip")
    cli_returns = _event_values(markers, "cli-return", "exit_code")

    current_failure = report["results"][0]
    exact_current_bug = (
        result.returncode == 12
        and report["version"] == 1
        and report["exit_code"] == 12
        and report["exit_meaning"] == "tls/sni failure"
        and report["summary"]
        == {
            "attempts": 1,
            "successes": 0,
            "failures": 1,
            "failure_rate": 1.0,
            "failures_by_stage": {"tls": 1},
            "hosts": {
                FIXTURE_HOST: {
                    "attempts": 1,
                    "successes": 0,
                    "failures": 1,
                    "failure_rate": 1.0,
                }
            },
            "max_failure_rate": 0.0,
        }
        and report["doh_context"] == {}
        and len(report["results"]) == 1
        and current_failure["host"] == FIXTURE_HOST
        and current_failure["round"] == 1
        and current_failure["ok"] is False
        and current_failure["stage"] == "tls"
        and current_failure["error"]
        == "SSLError: ('simulated certificate mismatch on TCP-reachable IPv6',)"
        and current_failure["system_addresses"] == [HEALTHY_IPV4, BAD_IPV6]
        and current_failure["remote_ip"] == BAD_IPV6
        and current_failure["status"] is None
        and current_failure["bytes_read"] == 0
        and tcp_attempts == [BAD_IPV6]
        and tls_attempts == [BAD_IPV6]
        and sni_names == [FIXTURE_HOST]
        and raw_closes == [BAD_IPV6]
        and tls_closes == []
        and http_requests == []
        and cli_returns == [12]
    )
    if exact_current_bug:
        _assert_nonnegative_timings(current_failure["timings_ms"], expect_ttfb=False)
        raise NetworkTlsAddressFallbackMissing(
            "the first TCP-reachable IPv6 address failed TLS and the healthy "
            "IPv4 address was never attempted"
        )

    assert result.returncode == 0
    assert report["version"] == 1
    assert report["exit_code"] == 0
    assert report["exit_meaning"] == "healthy"
    assert report["summary"] == {
        "attempts": 1,
        "successes": 1,
        "failures": 0,
        "failure_rate": 0.0,
        "failures_by_stage": {},
        "hosts": {
            FIXTURE_HOST: {
                "attempts": 1,
                "successes": 1,
                "failures": 0,
                "failure_rate": 0.0,
            }
        },
        "max_failure_rate": 0.0,
    }
    assert report["doh_context"] == {}
    assert len(report["results"]) == 1
    success = report["results"][0]
    assert {key: value for key, value in success.items() if key != "timings_ms"} == {
        "host": FIXTURE_HOST,
        "round": 1,
        "ok": True,
        "stage": "ok",
        "error": None,
        "system_addresses": [HEALTHY_IPV4, BAD_IPV6],
        "remote_ip": HEALTHY_IPV4,
        "status": 200,
        "bytes_read": len(HTTP_BODY),
    }
    _assert_nonnegative_timings(success["timings_ms"], expect_ttfb=True)

    assert tcp_attempts == [BAD_IPV6, HEALTHY_IPV4]
    assert tls_attempts == [BAD_IPV6, HEALTHY_IPV4]
    assert sni_names == [FIXTURE_HOST, FIXTURE_HOST]
    assert raw_closes == [BAD_IPV6, HEALTHY_IPV4]
    assert tls_closes == [HEALTHY_IPV4]
    assert http_requests == [HEALTHY_IPV4]
    assert cli_returns == [0]

    bad_close_index = next(
        index
        for index, marker in enumerate(markers)
        if marker == {"event": "raw-close", "remote_ip": BAD_IPV6}
    )
    healthy_connect_index = next(
        index
        for index, marker in enumerate(markers)
        if marker == {"event": "tcp-connect", "remote_ip": HEALTHY_IPV4}
    )
    assert bad_close_index < healthy_connect_index


@pytest.mark.xfail(
    strict=True,
    raises=NetworkTlsAddressFallbackMissing,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#65: all TLS-failing A/AAAA "
        "addresses are not attempted or retained in diagnostics"
    ),
)
def test_cli_reports_every_address_when_all_tls_handshakes_fail(
    tmp_path: Path,
) -> None:
    result, report, markers, _elapsed = _run_cli_fixture(tmp_path, "all-tls-fail")
    tcp_attempts = _event_values(markers, "tcp-connect", "remote_ip")
    tls_attempts = _event_values(markers, "tls-handshake", "remote_ip")
    sni_names = _event_values(markers, "tls-handshake", "server_hostname")
    raw_closes = _event_values(markers, "raw-close", "remote_ip")
    tls_closes = _event_values(markers, "tls-close", "remote_ip")
    http_requests = _event_values(markers, "http-request", "remote_ip")
    cli_returns = _event_values(markers, "cli-return", "exit_code")

    failure = report["results"][0]
    current_error = (
        "SSLError: ('simulated certificate mismatch on TCP-reachable IPv6',)"
    )
    exact_current_bug = (
        result.returncode == 12
        and report["version"] == 1
        and report["exit_code"] == 12
        and report["exit_meaning"] == "tls/sni failure"
        and report["summary"]["attempts"] == 1
        and report["summary"]["successes"] == 0
        and report["summary"]["failures"] == 1
        and report["summary"]["failures_by_stage"] == {"tls": 1}
        and report["doh_context"] == {}
        and len(report["results"]) == 1
        and failure["host"] == FIXTURE_HOST
        and failure["round"] == 1
        and failure["ok"] is False
        and failure["stage"] == "tls"
        and failure["error"] == current_error
        and failure["system_addresses"] == [HEALTHY_IPV4, BAD_IPV6]
        and failure["remote_ip"] == BAD_IPV6
        and failure["status"] is None
        and failure["bytes_read"] == 0
        and tcp_attempts == [BAD_IPV6]
        and tls_attempts == [BAD_IPV6]
        and sni_names == [FIXTURE_HOST]
        and raw_closes == [BAD_IPV6]
        and tls_closes == []
        and http_requests == []
        and cli_returns == [12]
    )
    if exact_current_bug:
        _assert_nonnegative_timings(failure["timings_ms"], expect_ttfb=False)
        raise NetworkTlsAddressFallbackMissing(
            "the all-address failure report contains only the first IPv6 attempt"
        )

    assert result.returncode == 12
    assert report["version"] == 1
    assert report["exit_code"] == 12
    assert report["exit_meaning"] == "tls/sni failure"
    assert report["summary"] == {
        "attempts": 1,
        "successes": 0,
        "failures": 1,
        "failure_rate": 1.0,
        "failures_by_stage": {"tls": 1},
        "hosts": {
            FIXTURE_HOST: {
                "attempts": 1,
                "successes": 0,
                "failures": 1,
                "failure_rate": 1.0,
            }
        },
        "max_failure_rate": 0.0,
    }
    assert report["doh_context"] == {}
    assert len(report["results"]) == 1
    assert failure["host"] == FIXTURE_HOST
    assert failure["round"] == 1
    assert failure["ok"] is False
    assert failure["stage"] == "tls"
    assert failure["system_addresses"] == [HEALTHY_IPV4, BAD_IPV6]
    assert failure["remote_ip"] == HEALTHY_IPV4
    assert failure["status"] is None
    assert failure["bytes_read"] == 0
    assert BAD_IPV6 in failure["error"]
    assert HEALTHY_IPV4 in failure["error"]
    assert "certificate mismatch on TCP-reachable IPv6" in failure["error"]
    assert "certificate mismatch on TCP-reachable IPv4" in failure["error"]
    _assert_nonnegative_timings(failure["timings_ms"], expect_ttfb=False)

    assert tcp_attempts == [BAD_IPV6, HEALTHY_IPV4]
    assert tls_attempts == [BAD_IPV6, HEALTHY_IPV4]
    assert sni_names == [FIXTURE_HOST, FIXTURE_HOST]
    assert raw_closes == [BAD_IPV6, HEALTHY_IPV4]
    assert tls_closes == []
    assert http_requests == []
    assert cli_returns == [12]


@pytest.mark.xfail(
    strict=True,
    raises=NetworkTlsFallbackExpectedFailure,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#65/#62: fallback is missing and "
        "all address attempts must share one complete target/round deadline"
    ),
)
def test_cli_fallback_addresses_share_one_complete_round_deadline(
    tmp_path: Path,
) -> None:
    result, report, markers, elapsed = _run_cli_fixture(tmp_path, "deadline")
    tcp_attempts = _event_values(markers, "tcp-connect", "remote_ip")
    tls_attempts = _event_values(markers, "tls-handshake", "remote_ip")
    sni_names = _event_values(markers, "tls-handshake", "server_hostname")
    raw_closes = _event_values(markers, "raw-close", "remote_ip")
    tls_closes = _event_values(markers, "tls-close", "remote_ip")
    http_requests = _event_values(markers, "http-request", "remote_ip")
    body_timeouts = _event_values(markers, "http-body-read", "timeout")
    socket_timeouts = _event_values(markers, "socket-timeout", "timeout")
    cli_returns = _event_values(markers, "cli-return", "exit_code")

    probe_result = report["results"][0]
    exact_missing_fallback = (
        result.returncode == 12
        and report["exit_code"] == 12
        and report["exit_meaning"] == "tls/sni failure"
        and report["summary"]["failures_by_stage"] == {"tls": 1}
        and probe_result["stage"] == "tls"
        and probe_result["remote_ip"] == BAD_IPV6
        and probe_result["error"]
        == "SSLError: ('simulated certificate mismatch on TCP-reachable IPv6',)"
        and tcp_attempts == [BAD_IPV6]
        and tls_attempts == [BAD_IPV6]
        and sni_names == [FIXTURE_HOST]
        and raw_closes == [BAD_IPV6]
        and tls_closes == []
        and http_requests == []
        and body_timeouts == []
        and cli_returns == [12]
    )
    if exact_missing_fallback:
        assert (
            SLOW_STAGE_SECONDS
            <= elapsed
            < (TARGET_TIMEOUT_SECONDS + DEADLINE_TOLERANCE_SECONDS)
        )
        _assert_nonnegative_timings(probe_result["timings_ms"], expect_ttfb=False)
        raise NetworkTlsAddressFallbackMissing(
            "the deadline scenario stopped at the first address before fallback"
        )

    exact_per_address_reset = (
        result.returncode == 0
        and report["exit_code"] == 0
        and report["exit_meaning"] == "healthy"
        and report["summary"]["failures"] == 0
        and probe_result["ok"] is True
        and probe_result["stage"] == "ok"
        and probe_result["remote_ip"] == HEALTHY_IPV4
        and tcp_attempts == [BAD_IPV6, HEALTHY_IPV4]
        and tls_attempts == [BAD_IPV6, HEALTHY_IPV4]
        and sni_names == [FIXTURE_HOST, FIXTURE_HOST]
        and raw_closes == [BAD_IPV6, HEALTHY_IPV4]
        and tls_closes == [HEALTHY_IPV4]
        and http_requests == [HEALTHY_IPV4]
        and len(body_timeouts) == 1
        and body_timeouts[0] == pytest.approx(TARGET_TIMEOUT_SECONDS)
        and socket_timeouts
        == pytest.approx([TARGET_TIMEOUT_SECONDS, TARGET_TIMEOUT_SECONDS])
        and cli_returns == [0]
        and elapsed > TARGET_TIMEOUT_SECONDS + DEADLINE_TOLERANCE_SECONDS / 2
    )
    if exact_per_address_reset:
        _assert_nonnegative_timings(probe_result["timings_ms"], expect_ttfb=True)
        raise NetworkFallbackDeadlineReset(
            "the second address received a fresh timeout and completed after the "
            "target/round deadline"
        )

    assert result.returncode == 13
    assert report["version"] == 1
    assert report["exit_code"] == 13
    assert report["exit_meaning"] == "http failure"
    assert report["summary"] == {
        "attempts": 1,
        "successes": 0,
        "failures": 1,
        "failure_rate": 1.0,
        "failures_by_stage": {"http": 1},
        "hosts": {
            FIXTURE_HOST: {
                "attempts": 1,
                "successes": 0,
                "failures": 1,
                "failure_rate": 1.0,
            }
        },
        "max_failure_rate": 0.0,
    }
    assert report["doh_context"] == {}
    assert len(report["results"]) == 1
    assert probe_result["host"] == FIXTURE_HOST
    assert probe_result["round"] == 1
    assert probe_result["ok"] is False
    assert probe_result["stage"] == "http"
    assert probe_result["system_addresses"] == [HEALTHY_IPV4, BAD_IPV6]
    assert probe_result["remote_ip"] == HEALTHY_IPV4
    assert probe_result["status"] == 200
    assert probe_result["bytes_read"] == 0
    assert "shared target deadline reached in HTTP body" in probe_result["error"]
    _assert_nonnegative_timings(probe_result["timings_ms"], expect_ttfb=True)
    assert (
        probe_result["timings_ms"]["total"]
        <= (TARGET_TIMEOUT_SECONDS + DEADLINE_TOLERANCE_SECONDS) * 1000
    )

    assert tcp_attempts == [BAD_IPV6, HEALTHY_IPV4]
    assert tls_attempts == [BAD_IPV6, HEALTHY_IPV4]
    assert sni_names == [FIXTURE_HOST, FIXTURE_HOST]
    assert raw_closes == [BAD_IPV6, HEALTHY_IPV4]
    assert tls_closes == [HEALTHY_IPV4]
    assert http_requests == [HEALTHY_IPV4]
    assert len(body_timeouts) == 1
    assert len(socket_timeouts) == 2
    assert socket_timeouts[0] == pytest.approx(TARGET_TIMEOUT_SECONDS)
    assert 0 < socket_timeouts[1] < socket_timeouts[0]
    assert body_timeouts[0] == pytest.approx(socket_timeouts[1])
    assert cli_returns == [13]
    assert elapsed <= TARGET_TIMEOUT_SECONDS + DEADLINE_TOLERANCE_SECONDS
