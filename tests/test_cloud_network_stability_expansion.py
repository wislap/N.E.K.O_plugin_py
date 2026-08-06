from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

import pytest

from scripts import check_github_network as network_probe
from scripts import check_github_package as package_probe


ROOT_DIR = Path(__file__).resolve().parents[1]
NETWORK_CHECKER = ROOT_DIR / "scripts" / "check_github_network.py"
PACKAGE_CHECKER = ROOT_DIR / "scripts" / "check_github_package.py"
NETWORK_WRAPPER = ROOT_DIR / "scripts" / "test_cloud_github_network.sh"
PACKAGE_BYTES = b"cloud-network-stability-package\n"
PACKAGE_SHA256 = hashlib.sha256(PACKAGE_BYTES).hexdigest()
LIVE_NETWORK_ENV = "MARKET_RUN_LIVE_GITHUB_NETWORK"

_NETWORK_MAIN_WRAPPER = r"""
import sys

from scripts import check_github_network as probe

mode = sys.argv[1]
ok = mode == "healthy"
stage = "ok" if ok else "dns"
probe.TARGETS = (probe.Target("fixture.github.test"),)


def deterministic_probe(target, round_number, timeout):
    if timeout != 0.25:
        raise AssertionError(f"unexpected timeout: {timeout}")
    return probe.ProbeResult(
        host=target.host,
        round=round_number,
        ok=ok,
        stage=stage,
        error=None if ok else "gaierror: deterministic DNS failure",
        system_addresses=["192.0.2.10"] if ok else [],
        remote_ip="192.0.2.10" if ok else None,
        status=200 if ok else None,
        bytes_read=16 if ok else 0,
        timings_ms={
            "dns": 1.0,
            "connect": 2.0 if ok else None,
            "tls": 3.0 if ok else None,
            "ttfb": 4.0 if ok else None,
            "total": 5.0,
        },
    )


probe.probe = deterministic_probe
raise SystemExit(probe.main([
    "--rounds", "2",
    "--timeout", "0.25",
    "--workers", "1",
    "--doh", "off",
    "--json",
]))
"""


class PackageReportLeakedQuerySecrets(AssertionError):
    """The package CLI emitted the exact known unredacted URL fingerprint."""


class CloudNetworkReportCollision(AssertionError):
    """Two valid cloud network runs overwrote the same report path."""


class LocalPackageServer(ThreadingHTTPServer):
    request_counts: Counter[str]

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
    ) -> None:
        super().__init__(server_address, handler_class)
        self.request_counts = Counter()


@contextmanager
def local_package_server() -> Iterator[tuple[LocalPackageServer, str]]:
    class Handler(BaseHTTPRequestHandler):
        server: LocalPackageServer

        def do_GET(self) -> None:
            self.server.request_counts[self.path] += 1
            if self.path.startswith("/source"):
                self.send_response(302)
                self.send_header(
                    "Location",
                    "/asset?X-Amz-Credential=redirect-secret"
                    "&X-Amz-Signature=signature-secret",
                )
                self.end_headers()
                return
            if self.path.startswith("/asset"):
                self.send_response(200)
                self.send_header("Content-Length", str(len(PACKAGE_BYTES)))
                self.end_headers()
                self.wfile.write(PACKAGE_BYTES)
                return
            if self.path == "/slow":
                time.sleep(0.2)
                self.send_response(200)
                self.send_header("Content-Length", str(len(PACKAGE_BYTES)))
                self.end_headers()
                try:
                    self.wfile.write(PACKAGE_BYTES)
                except BrokenPipeError:
                    pass
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = LocalPackageServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    body_error: BaseException | None = None
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    except BaseException as error:
        body_error = error
        raise
    finally:
        cleanup_errors: list[str] = []
        for label, operation in (
            ("shutdown", server.shutdown),
            ("server_close", server.server_close),
            ("thread join", lambda: server_thread.join(timeout=5)),
        ):
            try:
                operation()
            except BaseException as error:
                cleanup_errors.append(f"{label} failed: {type(error).__name__}: {error}")
        if server_thread.is_alive():
            cleanup_errors.append("server thread did not stop within 5 seconds")
        if cleanup_errors:
            message = "package test HTTP server cleanup failed: " + "; ".join(
                cleanup_errors
            )
            if body_error is not None:
                body_error.add_note(message)
            else:
                raise AssertionError(message)


def package_checker_command(url: str, *, rounds: int, timeout: float) -> list[str]:
    return [
        sys.executable,
        str(PACKAGE_CHECKER),
        "--url",
        url,
        "--expected-size",
        str(len(PACKAGE_BYTES)),
        "--expected-sha256",
        PACKAGE_SHA256,
        "--rounds",
        str(rounds),
        "--timeout",
        str(timeout),
        "--json",
    ]


def direct_local_connection_environment() -> dict[str, str]:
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


def probe_result(
    target: network_probe.Target,
    round_number: int,
    *,
    ok: bool,
    stage: str,
) -> network_probe.ProbeResult:
    return network_probe.ProbeResult(
        host=target.host,
        round=round_number,
        ok=ok,
        stage=stage,
        error=None if ok else "gaierror: temporary resolver failure",
        system_addresses=[] if stage == "dns" else ["192.0.2.10"],
        remote_ip="192.0.2.10" if ok else None,
        status=200 if ok else None,
        bytes_read=32 if ok else 0,
        timings_ms={
            "dns": 1.0,
            "connect": 2.0 if ok else None,
            "tls": 3.0 if ok else None,
            "ttfb": 4.0 if ok else None,
            "total": 10.0,
        },
    )


def test_network_report_keeps_every_host_and_round_after_transient_dns_failure(
    monkeypatch,
) -> None:
    targets = (
        network_probe.Target("github.com"),
        network_probe.Target("api.github.com"),
        network_probe.Target("raw.githubusercontent.com", "/fixture"),
    )
    calls: list[tuple[str, int, float]] = []

    def fake_probe(
        target: network_probe.Target,
        round_number: int,
        timeout: float,
    ) -> network_probe.ProbeResult:
        calls.append((target.host, round_number, timeout))
        failed = target.host == "raw.githubusercontent.com" and round_number == 1
        return probe_result(
            target,
            round_number,
            ok=not failed,
            stage="dns" if failed else "ok",
        )

    monkeypatch.setattr(network_probe, "TARGETS", targets)
    monkeypatch.setattr(network_probe, "probe", fake_probe)
    exit_code, report = network_probe.run(
        rounds=3,
        timeout=0.125,
        doh="off",
        max_failure_rate=0,
        workers=3,
    )

    assert exit_code == network_probe.EXIT_UNSTABLE
    assert report["summary"] == {
        "attempts": 9,
        "successes": 8,
        "failures": 1,
        "failure_rate": 0.1111,
        "failures_by_stage": {"dns": 1},
        "hosts": {
            "api.github.com": {
                "attempts": 3,
                "successes": 3,
                "failures": 0,
                "failure_rate": 0.0,
            },
            "github.com": {
                "attempts": 3,
                "successes": 3,
                "failures": 0,
                "failure_rate": 0.0,
            },
            "raw.githubusercontent.com": {
                "attempts": 3,
                "successes": 2,
                "failures": 1,
                "failure_rate": 0.3333,
            },
        },
        "max_failure_rate": 0,
    }
    assert [
        (result["host"], result["round"], result["stage"])
        for result in report["results"]
    ] == [
        ("github.com", 1, "ok"),
        ("api.github.com", 1, "ok"),
        ("raw.githubusercontent.com", 1, "dns"),
        ("github.com", 2, "ok"),
        ("api.github.com", 2, "ok"),
        ("raw.githubusercontent.com", 2, "ok"),
        ("github.com", 3, "ok"),
        ("api.github.com", 3, "ok"),
        ("raw.githubusercontent.com", 3, "ok"),
    ]
    assert Counter(calls) == Counter(
        (target.host, round_number, 0.125)
        for round_number in (1, 2, 3)
        for target in targets
    )


def test_doh_difference_is_reported_without_overriding_successful_system_dns(
    monkeypatch,
) -> None:
    targets = (
        network_probe.Target("github.com"),
        network_probe.Target("api.github.com"),
    )

    def successful_probe(
        target: network_probe.Target,
        round_number: int,
        timeout: float,
    ) -> network_probe.ProbeResult:
        assert timeout == 0.25
        return probe_result(target, round_number, ok=True, stage="ok")

    def different_doh(host: str, provider: str, timeout: float) -> list[str]:
        assert host in {"github.com", "api.github.com"}
        assert provider in {"cloudflare", "google"}
        assert timeout == 0.25
        return ["198.51.100.20"]

    monkeypatch.setattr(network_probe, "TARGETS", targets)
    monkeypatch.setattr(network_probe, "probe", successful_probe)
    monkeypatch.setattr(network_probe, "resolve_doh", different_doh)
    exit_code, report = network_probe.run(
        rounds=1,
        timeout=0.25,
        doh="both",
        max_failure_rate=0,
        workers=4,
    )

    assert exit_code == network_probe.EXIT_OK
    assert report["exit_meaning"] == "healthy"
    assert report["summary"]["failure_rate"] == 0.0
    assert set(report["doh_context"]) == {"github.com", "api.github.com"}
    for providers in report["doh_context"].values():
        assert set(providers) == {"cloudflare", "google"}
        for comparison in providers.values():
            assert comparison["addresses"] == ["198.51.100.20"]
            assert comparison["overlap"] == []
            assert comparison["different"] is True
            assert "not proof of DNS pollution" in comparison["warning"]


def test_package_checker_times_out_each_round_and_continues_sampling() -> None:
    with local_package_server() as (server, base_url):
        started = time.monotonic()
        result = subprocess.run(
            package_checker_command(f"{base_url}/slow", rounds=3, timeout=0.05),
            cwd=ROOT_DIR,
            env=direct_local_connection_environment(),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        elapsed = time.monotonic() - started

    assert result.returncode == 10, result.stderr
    assert elapsed < 2
    assert server.request_counts == Counter({"/slow": 3})
    report = json.loads(result.stdout)
    assert report["summary"] == {
        "attempt_count": 3,
        "success_count": 0,
        "failure_count": 3,
        "success_rate": 0.0,
        "failure_stages": ["network"],
    }
    assert [attempt["round"] for attempt in report["attempts"]] == [1, 2, 3]
    assert {attempt["stage"] for attempt in report["attempts"]} == {"network"}
    assert all(attempt["total_ms"] < 500 for attempt in report["attempts"])


def test_package_report_redacts_source_and_redirect_query_secrets() -> None:
    source_secret = "source-access-secret"
    with local_package_server() as (server, base_url):
        source_url = f"{base_url}/source?access_token={source_secret}"
        final_url = (
            f"{base_url}/asset?X-Amz-Credential=redirect-secret"
            "&X-Amz-Signature=signature-secret"
        )
        result = subprocess.run(
            package_checker_command(
                source_url,
                rounds=1,
                timeout=1,
            ),
            cwd=ROOT_DIR,
            env=direct_local_connection_environment(),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert server.request_counts == Counter(
        {
            f"/source?access_token={source_secret}": 1,
            (
                "/asset?X-Amz-Credential=redirect-secret"
                "&X-Amz-Signature=signature-secret"
            ): 1,
        }
    )
    report = json.loads(result.stdout)
    assert report["asset"]["expected_size"] == len(PACKAGE_BYTES)
    assert report["asset"]["expected_sha256"] == PACKAGE_SHA256
    assert report["summary"] == {
        "attempt_count": 1,
        "success_count": 1,
        "failure_count": 0,
        "success_rate": 1.0,
        "failure_stages": [],
    }
    assert len(report["attempts"]) == 1
    attempt = report["attempts"][0]
    assert attempt["round"] == 1
    assert attempt["ok"] is True
    assert attempt["stage"] == "ok"
    assert attempt["error"] is None
    assert attempt["status"] == 200
    assert attempt["redirects"] == 1
    assert attempt["bytes_read"] == len(PACKAGE_BYTES)
    assert attempt["sha256"] == PACKAGE_SHA256
    assert attempt["total_ms"] >= 0

    unredacted_fingerprint = (
        report["asset"].get("url"),
        attempt.get("source_url"),
        attempt.get("final_url"),
    )
    if unredacted_fingerprint == (source_url, source_url, final_url):
        raise PackageReportLeakedQuerySecrets(
            "asset.url/source_url retained the access token and final_url retained "
            "the GitHub-style signed redirect query"
        )

    serialized_report = json.dumps(report, sort_keys=True)
    for secret in (
        source_secret,
        "redirect-secret",
        "signature-secret",
    ):
        assert secret not in serialized_report


def test_package_report_redacts_url_userinfo_fragments_and_error_urls(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source_url = (
        "https://source-user:source-password@example.test/package.zip"
        "?access_token=source-query-secret#source-fragment-secret"
    )
    final_url = (
        "https://redirect-user:redirect-password@downloads.example.test/package.zip"
        "?X-Amz-Signature=redirect-query-secret#redirect-fragment-secret"
    )

    def fake_download_once(
        url: str,
        expected_size: int,
        expected_sha256: str,
        timeout: float,
        round_number: int,
    ) -> package_probe.Attempt:
        assert url == source_url
        return package_probe.Attempt(
            round=round_number,
            ok=False,
            stage="network",
            error=f"URLError while opening {final_url}",
            source_url=url,
            final_url=final_url,
            status=None,
            redirects=1,
            bytes_read=0,
            sha256=None,
            total_ms=1.0,
        )

    monkeypatch.setattr(package_probe, "download_once", fake_download_once)

    exit_code = package_probe.main(
        [
            "--url",
            source_url,
            "--expected-size",
            "1",
            "--expected-sha256",
            "0" * 64,
            "--json",
        ]
    )

    assert exit_code == package_probe.EXIT_NETWORK_FAILURE
    report = json.loads(capsys.readouterr().out)
    serialized_report = json.dumps(report, sort_keys=True)
    for secret in (
        "source-user",
        "source-password",
        "source-query-secret",
        "source-fragment-secret",
        "redirect-user",
        "redirect-password",
        "redirect-query-secret",
        "redirect-fragment-secret",
    ):
        assert secret not in serialized_report
    assert report["asset"]["url"] == (
        "https://example.test/package.zip?access_token=%3Credacted%3E"
    )
    assert report["attempts"][0]["final_url"] == (
        "https://downloads.example.test/package.zip?X-Amz-Signature=%3Credacted%3E"
    )


def write_executable(path: Path, contents: str) -> None:
    path.write_text(contents, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def run_network_wrapper(
    tmp_path: Path,
    *,
    report: dict,
) -> subprocess.CompletedProcess[str]:
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir(exist_ok=True)
    write_executable(
        binary_directory / "ssh",
        """#!/bin/sh
cat >/dev/null
printf 'ssh\n' >> "$FAKE_SSH_CALLS"
printf '%s' "$FAKE_SSH_REPORT"
""",
    )
    write_executable(
        binary_directory / "date",
        """#!/bin/sh
printf '20260806T120000Z\n'
""",
    )
    environment = {
        **os.environ,
        "PATH": f"{binary_directory}{os.pathsep}{os.environ['PATH']}",
        "MARKET_NETWORK_SSH_TARGET": "probe@example.invalid",
        "MARKET_NETWORK_REPORT_DIR": str(tmp_path / "reports"),
        "FAKE_SSH_REPORT": json.dumps(report),
        "FAKE_SSH_CALLS": str(tmp_path / "ssh-calls.txt"),
    }
    return subprocess.run(
        [str(NETWORK_WRAPPER)],
        cwd=ROOT_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )


@pytest.mark.xfail(
    strict=True,
    raises=CloudNetworkReportCollision,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#41: second-resolution report names "
        "overwrite rapid consecutive cloud network probes"
    ),
)
def test_network_cloud_wrapper_preserves_each_report_started_in_same_second(
    tmp_path: Path,
) -> None:
    first_report = {
        "summary": {"attempts": 1, "successes": 1, "failure_rate": 0.0},
        "results": [{"host": "github.com", "round": 1, "ok": True}],
    }
    second_report = {
        "summary": {"attempts": 1, "successes": 0, "failure_rate": 1.0},
        "results": [{"host": "github.com", "round": 1, "ok": False}],
    }

    first = run_network_wrapper(tmp_path, report=first_report)
    second = run_network_wrapper(tmp_path, report=second_report)
    assert first.returncode == second.returncode == 0
    assert first.stderr == second.stderr == ""
    assert "GitHub network: 1/1 passed; failure rate 0.00%" in first.stdout
    assert "GitHub network: 0/1 passed; failure rate 100.00%" in second.stdout
    assert (tmp_path / "ssh-calls.txt").read_text(encoding="utf-8").splitlines() == [
        "ssh",
        "ssh",
    ]
    reports = sorted((tmp_path / "reports").glob("github-network-*.json"))
    saved_payloads = [
        json.loads(path.read_text(encoding="utf-8")) for path in reports
    ]
    if len(saved_payloads) == 1 and saved_payloads[0] == second_report:
        raise CloudNetworkReportCollision(
            "both successful SSH invocations used the same second-resolution path; "
            "only the exact second JSON report survived"
        )

    assert len(saved_payloads) == 2
    assert {json.dumps(payload, sort_keys=True) for payload in saved_payloads} == {
        json.dumps(first_report, sort_keys=True),
        json.dumps(second_report, sort_keys=True),
    }


def test_network_checker_help_cli_contract_uses_argparse_main_stdout_and_exit() -> None:
    result = subprocess.run(
        [sys.executable, str(NETWORK_CHECKER), "--help"],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout.startswith("usage: check_github_network.py")
    for option in (
        "--rounds",
        "--timeout",
        "--doh",
        "--max-failure-rate",
        "--workers",
        "--json",
    ):
        assert option in result.stdout


@pytest.mark.parametrize(
    ("mode", "expected_exit", "expected_meaning", "expected_successes"),
    (
        ("healthy", 0, "healthy", 2),
        ("dns-failure", 10, "dns failure", 0),
    ),
)
def test_network_checker_main_cli_emits_json_and_propagates_exit_code(
    mode: str,
    expected_exit: int,
    expected_meaning: str,
    expected_successes: int,
) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _NETWORK_MAIN_WRAPPER, mode],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    assert result.returncode == expected_exit, result.stderr
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report["version"] == 1
    assert report["exit_code"] == expected_exit
    assert report["exit_meaning"] == expected_meaning
    assert report["summary"] == {
        "attempts": 2,
        "successes": expected_successes,
        "failures": 2 - expected_successes,
        "failure_rate": 0.0 if expected_successes else 1.0,
        "failures_by_stage": {} if expected_successes else {"dns": 2},
        "hosts": {
            "fixture.github.test": {
                "attempts": 2,
                "successes": expected_successes,
                "failures": 2 - expected_successes,
                "failure_rate": 0.0 if expected_successes else 1.0,
            }
        },
        "max_failure_rate": 0.0,
    }
    assert report["doh_context"] == {}
    assert [item["round"] for item in report["results"]] == [1, 2]
    assert {item["host"] for item in report["results"]} == {
        "fixture.github.test"
    }
    assert {item["stage"] for item in report["results"]} == {
        "ok" if expected_successes else "dns"
    }


@pytest.mark.skipif(
    os.getenv(LIVE_NETWORK_ENV) != "1",
    reason=f"set {LIVE_NETWORK_ENV}=1 on the cloud host to run the live GitHub soak",
)
def test_live_short_multi_url_github_network_soak() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(NETWORK_CHECKER),
            "--rounds",
            "2",
            "--timeout",
            "3",
            "--workers",
            "6",
            "--doh",
            "both",
            "--json",
        ],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )

    assert result.returncode == 0, result.stdout or result.stderr
    assert result.stderr == ""
    report = json.loads(result.stdout)
    expected_hosts = {
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
    assert set(report["summary"]["hosts"]) == expected_hosts
    assert report["summary"]["attempts"] == 12
    assert report["summary"]["successes"] == 12
    result_keys = [(item["host"], item["round"]) for item in report["results"]]
    assert len(result_keys) == len(set(result_keys)) == 12
    assert set(report["doh_context"]) == expected_hosts
    for host in expected_hosts:
        providers = report["doh_context"][host]
        assert set(providers) == {"cloudflare", "google"}
        for provider in ("cloudflare", "google"):
            comparison = providers[provider]
            assert "error" not in comparison, (host, provider, comparison)
            assert comparison["addresses"], (host, provider, comparison)
