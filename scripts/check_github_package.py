#!/usr/bin/env python3
"""Download an immutable GitHub release asset and verify its exact bytes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass


EXIT_OK = 0
EXIT_USAGE = 2
EXIT_NETWORK_FAILURE = 10
EXIT_HTTP_FAILURE = 11
EXIT_SIZE_FAILURE = 12
EXIT_SHA256_FAILURE = 13
EXIT_UNSTABLE = 14

STAGE_EXIT_CODES = {
    "network": EXIT_NETWORK_FAILURE,
    "http": EXIT_HTTP_FAILURE,
    "size": EXIT_SIZE_FAILURE,
    "sha256": EXIT_SHA256_FAILURE,
}

_URL_IN_TEXT = re.compile(r"https?://[^\s]+")
_REDACTED = "<redacted>"


@dataclass
class Attempt:
    round: int
    ok: bool
    stage: str
    error: str | None
    source_url: str
    final_url: str | None
    status: int | None
    redirects: int
    bytes_read: int
    sha256: str | None
    total_ms: float


class RedirectCounter(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        super().__init__()
        self.redirects = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        self.redirects += 1
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def _sanitize_report_url(url: str) -> str:
    """Remove credentials from a URL without changing the URL used for requests."""
    parsed = urllib.parse.urlsplit(url)
    hostname = parsed.hostname
    if hostname is None:
        return _REDACTED
    if ":" in hostname:
        hostname = f"[{hostname}]"
    try:
        port = f":{parsed.port}" if parsed.port is not None else ""
    except ValueError:
        port = ""
    redacted_query = urllib.parse.urlencode(
        [
            (key, _REDACTED)
            for key, _value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        ]
    )
    return urllib.parse.urlunsplit(
        (parsed.scheme, f"{hostname}{port}", parsed.path, redacted_query, "")
    )


def _sanitize_report_error(error: str | None) -> str | None:
    if error is None:
        return None
    return _URL_IN_TEXT.sub(lambda match: _sanitize_report_url(match.group()), error)


def _attempt_report(attempt: Attempt) -> dict[str, object]:
    report = asdict(attempt)
    report["source_url"] = _sanitize_report_url(attempt.source_url)
    if attempt.final_url is not None:
        report["final_url"] = _sanitize_report_url(attempt.final_url)
    report["error"] = _sanitize_report_error(attempt.error)
    return report


def download_once(url: str, expected_size: int, expected_sha256: str, timeout: float, round_number: int) -> Attempt:
    started = time.perf_counter()
    redirects = RedirectCounter()
    opener = urllib.request.build_opener(redirects)
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/octet-stream",
            "User-Agent": "N.E.K.O-PluginMarket-package-probe/1.0",
        },
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
            final_url = response.geturl()
            if status != 200:
                return Attempt(
                    round_number, False, "http", f"unexpected HTTP status {status}", url,
                    final_url, status, redirects.redirects, 0, None, _elapsed_ms(started),
                )
            digest = hashlib.sha256()
            bytes_read = 0
            while chunk := response.read(64 * 1024):
                bytes_read += len(chunk)
                digest.update(chunk)
            actual_sha256 = digest.hexdigest()
    except urllib.error.HTTPError as exc:
        return Attempt(
            round_number, False, "http", f"unexpected HTTP status {exc.code}", url,
            exc.geturl(), exc.code, redirects.redirects, 0, None, _elapsed_ms(started),
        )
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        return Attempt(
            round_number, False, "network", f"{type(exc).__name__}: {exc}", url,
            None, None, redirects.redirects, 0, None, _elapsed_ms(started),
        )

    if bytes_read != expected_size:
        return Attempt(
            round_number, False, "size",
            f"expected {expected_size} bytes, downloaded {bytes_read}", url, final_url,
            status, redirects.redirects, bytes_read, actual_sha256, _elapsed_ms(started),
        )
    if actual_sha256 != expected_sha256:
        return Attempt(
            round_number, False, "sha256",
            f"expected sha256 {expected_sha256}, got {actual_sha256}", url, final_url,
            status, redirects.redirects, bytes_read, actual_sha256, _elapsed_ms(started),
        )
    return Attempt(
        round_number, True, "ok", None, url, final_url, status,
        redirects.redirects, bytes_read, actual_sha256, _elapsed_ms(started),
    )


def assess(attempts: list[Attempt]) -> tuple[int, dict[str, object]]:
    successes = sum(attempt.ok for attempt in attempts)
    failure_stages = sorted({attempt.stage for attempt in attempts if not attempt.ok})
    summary: dict[str, object] = {
        "attempt_count": len(attempts),
        "success_count": successes,
        "failure_count": len(attempts) - successes,
        "success_rate": successes / len(attempts),
        "failure_stages": failure_stages,
    }
    if successes == len(attempts):
        return EXIT_OK, summary
    if successes or len(failure_stages) != 1:
        return EXIT_UNSTABLE, summary
    return STAGE_EXIT_CODES[failure_stages[0]], summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--expected-size", required=True, type=int)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    parsed_url = urllib.parse.urlparse(args.url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        parser.error("--url must be an absolute HTTP(S) URL")
    args.expected_sha256 = args.expected_sha256.lower()
    if args.expected_size < 0 or args.rounds <= 0 or args.timeout <= 0:
        parser.error("size must be non-negative; rounds and timeout must be positive")
    if len(args.expected_sha256) != 64 or any(character not in "0123456789abcdef" for character in args.expected_sha256):
        parser.error("--expected-sha256 must be 64 hexadecimal characters")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    attempts = [
        download_once(args.url, args.expected_size, args.expected_sha256, args.timeout, round_number)
        for round_number in range(1, args.rounds + 1)
    ]
    exit_code, summary = assess(attempts)
    report = {
        "asset": {
            "url": _sanitize_report_url(args.url),
            "expected_size": args.expected_size,
            "expected_sha256": args.expected_sha256,
        },
        "summary": summary,
        "attempts": [_attempt_report(attempt) for attempt in attempts],
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            f"GitHub package: {summary['success_count']}/{summary['attempt_count']} passed "
            f"({summary['success_rate']:.2%})"
        )
        for attempt in attempts:
            print(
                f"- round {attempt.round}: {attempt.stage}; status={attempt.status}; "
                f"bytes={attempt.bytes_read}; total={attempt.total_ms:.2f} ms"
            )
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
