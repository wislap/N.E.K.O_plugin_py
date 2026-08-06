#!/usr/bin/env python3
"""Measure GitHub endpoint reachability from the machine running this script.

The probe deliberately uses only the Python standard library.  It resolves each
hostname for every round, connects to one of the returned addresses, and still
uses the hostname for TLS SNI and certificate verification.  DoH answers are
context only: CDN answers commonly differ by resolver and are never used to
decide whether a probe passed.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import socket
import ssl
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Iterable


EXIT_OK = 0
EXIT_INTERNAL = 2
EXIT_DNS_FAILURE = 10
EXIT_CONNECT_FAILURE = 11
EXIT_TLS_FAILURE = 12
EXIT_HTTP_FAILURE = 13
EXIT_UNSTABLE = 14

MAX_BODY_BYTES = 64 * 1024


@dataclass(frozen=True)
class Target:
    host: str
    path: str = "/"
    accepted_statuses: tuple[int, ...] = (200, 206)


TARGETS = (
    Target("github.com"),
    Target("api.github.com"),
    Target("raw.githubusercontent.com", "/github/gitignore/main/README.md"),
    Target("codeload.github.com", "/octocat/Hello-World/zip/refs/heads/master"),
    # These CDN origins intentionally have no index resource.  Their stable
    # 403/404 response still exercises DNS, TCP, certificate/SNI, and HTTP.
    Target("objects.githubusercontent.com", accepted_statuses=(403, 404)),
    Target("release-assets.githubusercontent.com", accepted_statuses=(403, 404)),
)


@dataclass
class ProbeResult:
    host: str
    round: int
    ok: bool
    stage: str
    error: str | None
    system_addresses: list[str]
    remote_ip: str | None
    status: int | None
    bytes_read: int
    timings_ms: dict[str, float | None]


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


def normalize_addresses(addresses: Iterable[str]) -> list[str]:
    """Validate, deduplicate, and deterministically order IP addresses."""
    unique = {str(ipaddress.ip_address(address)) for address in addresses}
    return sorted(unique, key=lambda value: (ipaddress.ip_address(value).version, value))


def is_acceptable_status(target: Target, status: int) -> bool:
    return status in target.accepted_statuses


def resolve_system(host: str, port: int = 443) -> tuple[list[tuple[int, str]], float]:
    started = time.perf_counter()
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    elapsed = _elapsed_ms(started)
    seen: set[tuple[int, str]] = set()
    addresses: list[tuple[int, str]] = []
    for family, _socktype, _proto, _canonname, sockaddr in records:
        item = (family, sockaddr[0])
        if family in (socket.AF_INET, socket.AF_INET6) and item not in seen:
            seen.add(item)
            addresses.append(item)
    if not addresses:
        raise socket.gaierror(f"no A or AAAA records returned for {host}")
    return addresses, elapsed


def _connect(addresses: list[tuple[int, str]], timeout: float) -> tuple[socket.socket, str, float]:
    started = time.perf_counter()
    errors: list[str] = []
    for family, address in addresses:
        raw = socket.socket(family, socket.SOCK_STREAM)
        raw.settimeout(timeout)
        try:
            raw.connect((address, 443))
            return raw, address, _elapsed_ms(started)
        except OSError as exc:
            errors.append(f"{address}: {type(exc).__name__}: {exc}")
            raw.close()
    raise ConnectionError("; ".join(errors) or "no address available")


def probe(target: Target, round_number: int, timeout: float) -> ProbeResult:
    timings: dict[str, float | None] = {
        "dns": None,
        "connect": None,
        "tls": None,
        "ttfb": None,
        "total": None,
    }
    total_started = time.perf_counter()
    addresses: list[tuple[int, str]] = []
    remote_ip: str | None = None
    status: int | None = None
    bytes_read = 0

    dns_started = time.perf_counter()
    try:
        addresses, timings["dns"] = resolve_system(target.host)
    except (OSError, socket.gaierror) as exc:
        timings["dns"] = _elapsed_ms(dns_started)
        timings["total"] = _elapsed_ms(total_started)
        return _failed(target, round_number, "dns", exc, addresses, remote_ip, status, bytes_read, timings)

    raw: socket.socket | None = None
    tls_socket: ssl.SSLSocket | None = None
    try:
        connect_started = time.perf_counter()
        try:
            raw, remote_ip, timings["connect"] = _connect(addresses, timeout)
        except (OSError, ConnectionError) as exc:
            timings["connect"] = _elapsed_ms(connect_started)
            return _failed(
                target,
                round_number,
                "connect",
                exc,
                addresses,
                remote_ip,
                status,
                bytes_read,
                timings,
                total_started,
            )

        tls_started = time.perf_counter()
        try:
            tls_socket = ssl.create_default_context().wrap_socket(raw, server_hostname=target.host)
            raw = None  # ownership transferred to tls_socket
            timings["tls"] = _elapsed_ms(tls_started)
        except (OSError, ssl.SSLError) as exc:
            timings["tls"] = _elapsed_ms(tls_started)
            return _failed(
                target,
                round_number,
                "tls",
                exc,
                addresses,
                remote_ip,
                status,
                bytes_read,
                timings,
                total_started,
            )

        request = (
            f"GET {target.path} HTTP/1.1\r\n"
            f"Host: {target.host}\r\n"
            "User-Agent: neko-market-network-check/1\r\n"
            "Accept: */*\r\n"
            "Range: bytes=0-1023\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        ttfb_started = time.perf_counter()
        tls_socket.sendall(request)
        response = http.client.HTTPResponse(tls_socket)
        response.begin()
        timings["ttfb"] = _elapsed_ms(ttfb_started)
        status = response.status
        bytes_read = len(response.read(MAX_BODY_BYTES))
        timings["total"] = _elapsed_ms(total_started)

        if is_acceptable_status(target, status):
            return ProbeResult(
                target.host,
                round_number,
                True,
                "ok",
                None,
                normalize_addresses(address for _family, address in addresses),
                remote_ip,
                status,
                bytes_read,
                timings,
            )
        return _failed(
            target,
            round_number,
            "http",
            RuntimeError(f"HTTP {status}"),
            addresses,
            remote_ip,
            status,
            bytes_read,
            timings,
            total_started,
        )
    except (OSError, http.client.HTTPException) as exc:
        stage = "http" if tls_socket is not None else "connect"
        if stage == "http" and timings["ttfb"] is None:
            timings["ttfb"] = _elapsed_ms(ttfb_started)
        return _failed(
            target,
            round_number,
            stage,
            exc,
            addresses,
            remote_ip,
            status,
            bytes_read,
            timings,
            total_started,
        )
    finally:
        if tls_socket is not None:
            tls_socket.close()
        if raw is not None:
            raw.close()


def _failed(
    target: Target,
    round_number: int,
    stage: str,
    exc: BaseException,
    addresses: list[tuple[int, str]],
    remote_ip: str | None,
    status: int | None,
    bytes_read: int,
    timings: dict[str, float | None],
    total_started: float | None = None,
) -> ProbeResult:
    if timings["total"] is None:
        timings["total"] = _elapsed_ms(total_started or time.perf_counter())
    message = f"{type(exc).__name__}: {exc}"
    return ProbeResult(
        target.host,
        round_number,
        False,
        stage,
        message[:500],
        normalize_addresses(address for _family, address in addresses),
        remote_ip,
        status,
        bytes_read,
        timings,
    )


DOH_ENDPOINTS = {
    "cloudflare": "https://cloudflare-dns.com/dns-query",
    "google": "https://dns.google/resolve",
}


def resolve_doh(host: str, provider: str, timeout: float) -> list[str]:
    query = urllib.parse.urlencode({"name": host, "type": "A"})
    request = urllib.request.Request(
        f"{DOH_ENDPOINTS[provider]}?{query}",
        headers={"Accept": "application/dns-json", "User-Agent": "neko-market-network-check/1"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    return normalize_addresses(
        answer["data"]
        for answer in payload.get("Answer", [])
        if answer.get("type") == 1 and isinstance(answer.get("data"), str)
    )


def compare_dns_answers(system: Iterable[str], doh: Iterable[str]) -> dict[str, Any]:
    system_set = set(normalize_addresses(system))
    doh_set = set(normalize_addresses(doh))
    overlap = sorted(system_set & doh_set)
    return {
        "overlap": overlap,
        "different": system_set != doh_set,
        "warning": (
            "resolver answers differ; this is normal for GitHub CDN routing and is not proof of DNS pollution"
            if system_set != doh_set
            else None
        ),
    }


def assess(results: list[ProbeResult], max_failure_rate: float) -> tuple[int, dict[str, Any]]:
    failures = [result for result in results if not result.ok]
    by_stage = Counter(result.stage for result in failures)
    host_stats: dict[str, dict[str, Any]] = {}
    for host in sorted({result.host for result in results}):
        host_results = [result for result in results if result.host == host]
        count = len(host_results)
        failed = sum(not result.ok for result in host_results)
        host_stats[host] = {
            "attempts": count,
            "successes": count - failed,
            "failures": failed,
            "failure_rate": round(failed / count, 4) if count else 1.0,
        }

    summary = {
        "attempts": len(results),
        "successes": len(results) - len(failures),
        "failures": len(failures),
        "failure_rate": round(len(failures) / len(results), 4) if results else 1.0,
        "failures_by_stage": dict(sorted(by_stage.items())),
        "hosts": host_stats,
        "max_failure_rate": max_failure_rate,
    }
    if not results:
        return EXIT_INTERNAL, summary
    if not failures or all(stats["failure_rate"] <= max_failure_rate for stats in host_stats.values()):
        return EXIT_OK, summary

    # A partial success is an instability signal; detailed stage counts retain
    # the root cause without pretending a single failure category explains all.
    if any(result.ok for result in results):
        return EXIT_UNSTABLE, summary

    stages = set(by_stage)
    if stages == {"dns"}:
        return EXIT_DNS_FAILURE, summary
    if stages == {"connect"}:
        return EXIT_CONNECT_FAILURE, summary
    if stages == {"tls"}:
        return EXIT_TLS_FAILURE, summary
    if stages == {"http"}:
        return EXIT_HTTP_FAILURE, summary
    return EXIT_UNSTABLE, summary


def _doh_providers(value: str) -> tuple[str, ...]:
    if value == "both":
        return ("cloudflare", "google")
    if value == "off":
        return ()
    return (value,)


def run(
    rounds: int,
    timeout: float,
    doh: str,
    max_failure_rate: float,
    workers: int = len(TARGETS),
) -> tuple[int, dict[str, Any]]:
    results: list[ProbeResult] = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for round_number in range(1, rounds + 1):
            futures = [
                executor.submit(probe, target, round_number, timeout)
                for target in TARGETS
            ]
            # Keep report order deterministic while probing all hosts in the
            # same sampling round concurrently.
            results.extend(future.result() for future in futures)

    dns_context: dict[str, Any] = {}
    providers = _doh_providers(doh)
    if providers:
        system_ipv4_by_host: dict[str, list[str]] = {}
        for target in TARGETS:
            system = next(
                (
                    item.system_addresses
                    for item in results
                    if item.host == target.host and item.system_addresses
                ),
                [],
            )
            # The DoH request above deliberately asks only for A records, so
            # compare it to the same record family.  IPv6 presence alone must
            # not manufacture a resolver-difference warning.
            system_ipv4 = [
                address
                for address in system
                if ipaddress.ip_address(address).version == 4
            ]
            system_ipv4_by_host[target.host] = system_ipv4
            dns_context[target.host] = {}
        with ThreadPoolExecutor(max_workers=workers) as executor:
            tasks = [
                (
                    target,
                    provider,
                    executor.submit(resolve_doh, target.host, provider, timeout),
                )
                for target in TARGETS
                for provider in providers
            ]
            for target, provider, future in tasks:
                try:
                    answers = future.result()
                    dns_context[target.host][provider] = {
                        "addresses": answers,
                        **compare_dns_answers(system_ipv4_by_host[target.host], answers),
                    }
                except Exception as exc:  # DoH is optional context, never probe truth.
                    dns_context[target.host][provider] = {
                        "addresses": [],
                        "error": f"{type(exc).__name__}: {exc}"[:500],
                        "warning": "optional DoH comparison failed; system probe result is unchanged",
                    }

    exit_code, summary = assess(results, max_failure_rate)
    return exit_code, {
        "version": 1,
        "exit_code": exit_code,
        "exit_meaning": {
            EXIT_OK: "healthy",
            EXIT_INTERNAL: "internal/no-results",
            EXIT_DNS_FAILURE: "dns failure",
            EXIT_CONNECT_FAILURE: "tcp connect failure",
            EXIT_TLS_FAILURE: "tls/sni failure",
            EXIT_HTTP_FAILURE: "http failure",
            EXIT_UNSTABLE: "high failure rate or mixed failures",
        }[exit_code],
        "summary": summary,
        "results": [asdict(result) for result in results],
        "doh_context": dns_context,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check GitHub DNS, TLS, HTTP, and latency stability.")
    parser.add_argument("--rounds", type=int, default=3, help="Probe rounds per hostname (default: 3).")
    parser.add_argument("--timeout", type=float, default=8.0, help="Per-operation timeout seconds (default: 8).")
    parser.add_argument(
        "--doh",
        choices=("off", "cloudflare", "google", "both"),
        default="off",
        help="Optional DNS-over-HTTPS comparison; differences are warnings only.",
    )
    parser.add_argument(
        "--max-failure-rate",
        type=float,
        default=0.0,
        help="Allowed failure ratio per host, from 0 to 1 (default: 0).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=len(TARGETS),
        help=f"Concurrent hostname probes per round (default: {len(TARGETS)}).",
    )
    parser.add_argument("--json", action="store_true", help="Emit one JSON document for automation.")
    return parser


def _validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.rounds < 1:
        parser.error("--rounds must be at least 1")
    if args.timeout <= 0:
        parser.error("--timeout must be greater than 0")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    if not 0 <= args.max_failure_rate <= 1:
        parser.error("--max-failure-rate must be between 0 and 1")


def _print_text(report: dict[str, Any]) -> None:
    for result in report["results"]:
        timings = result["timings_ms"]
        print(
            f"[{('OK' if result['ok'] else 'FAIL')}] round={result['round']} host={result['host']} "
            f"stage={result['stage']} status={result['status']} remote_ip={result['remote_ip']} "
            f"dns={timings['dns']}ms connect={timings['connect']}ms tls={timings['tls']}ms "
            f"ttfb={timings['ttfb']}ms total={timings['total']}ms"
        )
        if result["error"]:
            print(f"  error: {result['error']}")
    for host, providers in report["doh_context"].items():
        for provider, comparison in providers.items():
            if comparison.get("warning"):
                print(f"[WARN] {host} {provider}: {comparison['warning']}")
    summary = report["summary"]
    print(
        f"summary: {summary['successes']}/{summary['attempts']} passed, "
        f"failure_rate={summary['failure_rate']:.2%}, result={report['exit_meaning']} "
        f"(exit {report['exit_code']})"
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_args(parser, args)
    exit_code, report = run(
        args.rounds,
        args.timeout,
        args.doh,
        args.max_failure_rate,
        args.workers,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_text(report)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
