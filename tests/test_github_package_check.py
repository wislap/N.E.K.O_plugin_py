from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator


ROOT_DIR = Path(__file__).resolve().parents[1]
CHECKER = ROOT_DIR / "scripts" / "check_github_package.py"
PACKAGE_BYTES = b"immutable-neko-plugin-fixture\n"
PACKAGE_SHA256 = hashlib.sha256(PACKAGE_BYTES).hexdigest()


@contextmanager
def package_server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/asset.neko-plugin")
                self.end_headers()
                return
            if self.path == "/missing":
                self.send_response(404)
                self.end_headers()
                return
            if self.path == "/asset.neko-plugin":
                self.send_response(200)
                self.send_header("Content-Length", str(len(PACKAGE_BYTES)))
                self.end_headers()
                self.wfile.write(PACKAGE_BYTES)
                return
            self.send_response(500)
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join()


def run_checker(url: str, *, size: int, sha256: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(CHECKER),
            "--url",
            url,
            "--expected-size",
            str(size),
            "--expected-sha256",
            sha256,
            "--rounds",
            "1",
            "--timeout",
            "2",
            "--json",
        ],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        check=False,
    )


def test_checker_follows_redirect_and_validates_downloaded_bytes():
    with package_server() as base_url:
        result = run_checker(
            f"{base_url}/redirect",
            size=len(PACKAGE_BYTES),
            sha256=PACKAGE_SHA256,
        )

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    attempt = report["attempts"][0]
    assert attempt["ok"] is True
    assert attempt["status"] == 200
    assert attempt["redirects"] == 1
    assert attempt["bytes_read"] == len(PACKAGE_BYTES)
    assert attempt["sha256"] == PACKAGE_SHA256


def test_checker_reports_non_200_response():
    with package_server() as base_url:
        result = run_checker(
            f"{base_url}/missing",
            size=len(PACKAGE_BYTES),
            sha256=PACKAGE_SHA256,
        )

    assert result.returncode == 11
    report = json.loads(result.stdout)
    assert report["attempts"][0]["stage"] == "http"
    assert report["attempts"][0]["status"] == 404


def test_checker_rejects_unexpected_size():
    with package_server() as base_url:
        result = run_checker(
            f"{base_url}/asset.neko-plugin",
            size=len(PACKAGE_BYTES) + 1,
            sha256=PACKAGE_SHA256,
        )

    assert result.returncode == 12
    report = json.loads(result.stdout)
    assert report["attempts"][0]["stage"] == "size"
    assert report["attempts"][0]["bytes_read"] == len(PACKAGE_BYTES)


def test_checker_rejects_sha256_mismatch():
    with package_server() as base_url:
        result = run_checker(
            f"{base_url}/asset.neko-plugin",
            size=len(PACKAGE_BYTES),
            sha256="0" * 64,
        )

    assert result.returncode == 13
    report = json.loads(result.stdout)
    assert report["attempts"][0]["stage"] == "sha256"
    assert report["attempts"][0]["sha256"] == PACKAGE_SHA256
