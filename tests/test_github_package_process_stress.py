from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator


ROOT_DIR = Path(__file__).resolve().parents[1]
CHECKER = ROOT_DIR / "scripts" / "check_github_package.py"

# Fixed 2 MiB package fixture. The digest is an independently recorded known value,
# so the checker is not compared with a digest calculated by the test at runtime.
PACKAGE_BYTES = bytes(range(256)) * 8192
PACKAGE_SIZE = 2_097_152
PACKAGE_SHA256 = "91d3beb88a9b2f778a6c44a1c53b63d3c79931845a9aef84b3fb414610bd1938"
PROCESS_COUNT = 10
ROUNDS = 3
SERVER_CHUNK_SIZE = 8 * 1024
SERVER_CHUNK_DELAY_SECONDS = 0.0005
TRUNCATED_SIZE = SERVER_CHUNK_SIZE * 2
TRUNCATED_SHA256 = "a1f259d4365ed4320c377ce26f5c8c56dcdc9a89e7b641bfd8eabfbbeac86654"


class RecordingPackageServer(ThreadingHTTPServer):
    request_counts: Counter[str]
    active_downloads: int
    max_active_downloads: int
    state_lock: threading.Lock

    def __init__(self, server_address: tuple[str, int], handler_class: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(server_address, handler_class)
        self.request_counts = Counter()
        self.active_downloads = 0
        self.max_active_downloads = 0
        self.state_lock = threading.Lock()

    def record_request(self, path: str) -> None:
        with self.state_lock:
            self.request_counts[path] += 1

    def begin_download(self) -> None:
        with self.state_lock:
            self.active_downloads += 1
            self.max_active_downloads = max(self.max_active_downloads, self.active_downloads)

    def end_download(self) -> None:
        with self.state_lock:
            self.active_downloads -= 1


@contextmanager
def slow_package_server() -> Iterator[tuple[RecordingPackageServer, str]]:
    class Handler(BaseHTTPRequestHandler):
        server: RecordingPackageServer

        def do_GET(self) -> None:
            self.server.record_request(self.path)
            if self.path.startswith("/redirect/client-"):
                client_id = self.path.removeprefix("/redirect/")
                self.send_response(302)
                self.send_header("Location", f"/asset.neko-plugin/{client_id}")
                self.end_headers()
                return
            if self.path.startswith("/asset.neko-plugin/client-"):
                self.server.begin_download()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(PACKAGE_SIZE))
                    self.end_headers()
                    for offset in range(0, PACKAGE_SIZE, SERVER_CHUNK_SIZE):
                        self.wfile.write(PACKAGE_BYTES[offset : offset + SERVER_CHUNK_SIZE])
                        self.wfile.flush()
                        time.sleep(SERVER_CHUNK_DELAY_SECONDS)
                finally:
                    self.server.end_download()
                return
            if self.path == "/truncated.neko-plugin":
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(PACKAGE_SIZE))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(PACKAGE_BYTES[:TRUNCATED_SIZE])
                self.wfile.flush()
                self.close_connection = True
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = RecordingPackageServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    body_error: BaseException | None = None
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    except BaseException as error:
        body_error = error
        raise
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        if server_thread.is_alive():
            message = "package test HTTP server did not stop within 5 seconds"
            if body_error is not None:
                body_error.add_note(message)
            else:
                raise AssertionError(message)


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
        "5",
        "--json",
    ]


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


def test_concurrent_checker_processes_produce_independent_complete_reports() -> None:
    with slow_package_server() as (server, base_url):
        source_urls = [f"{base_url}/redirect/client-{client_number}" for client_number in range(PROCESS_COUNT)]
        processes = [
            subprocess.Popen(
                checker_command(source_url),
                cwd=ROOT_DIR,
                env=direct_connection_environment(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for source_url in source_urls
        ]
        try:
            outputs = [process.communicate(timeout=25) for process in processes]
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=5)

    assert server.max_active_downloads >= 2
    assert sum(server.request_counts.values()) == PROCESS_COUNT * ROUNDS * 2

    for client_number, (process, source_url, (stdout, stderr)) in enumerate(
        zip(processes, source_urls, outputs, strict=True)
    ):
        assert process.returncode == 0, f"client {client_number}: {stderr}"
        assert stderr == ""
        report = json.loads(stdout)
        final_url = f"{base_url}/asset.neko-plugin/client-{client_number}"

        assert report["asset"] == {
            "expected_sha256": PACKAGE_SHA256,
            "expected_size": PACKAGE_SIZE,
            "url": source_url,
        }
        assert report["summary"] == {
            "attempt_count": ROUNDS,
            "failure_count": 0,
            "failure_stages": [],
            "success_count": ROUNDS,
            "success_rate": 1.0,
        }
        assert [attempt["round"] for attempt in report["attempts"]] == [1, 2, 3]
        for attempt in report["attempts"]:
            assert attempt["ok"] is True
            assert attempt["stage"] == "ok"
            assert attempt["error"] is None
            assert attempt["source_url"] == source_url
            assert attempt["final_url"] == final_url
            assert attempt["status"] == 200
            assert attempt["redirects"] == 1
            assert attempt["bytes_read"] == PACKAGE_SIZE
            assert attempt["sha256"] == PACKAGE_SHA256

        assert server.request_counts[f"/redirect/client-{client_number}"] == ROUNDS
        assert server.request_counts[f"/asset.neko-plugin/client-{client_number}"] == ROUNDS


def test_checker_classifies_every_round_when_response_is_truncated() -> None:
    with slow_package_server() as (server, base_url):
        source_url = f"{base_url}/truncated.neko-plugin"
        result = subprocess.run(
            checker_command(source_url),
            cwd=ROOT_DIR,
            env=direct_connection_environment(),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    assert result.returncode == 12, result.stderr
    assert result.stderr == ""
    assert server.request_counts == Counter({"/truncated.neko-plugin": ROUNDS})

    report = json.loads(result.stdout)
    assert report["summary"] == {
        "attempt_count": ROUNDS,
        "failure_count": ROUNDS,
        "failure_stages": ["size"],
        "success_count": 0,
        "success_rate": 0.0,
    }
    assert [attempt["round"] for attempt in report["attempts"]] == [1, 2, 3]
    for attempt in report["attempts"]:
        assert attempt["ok"] is False
        assert attempt["stage"] == "size"
        assert attempt["error"] == f"expected {PACKAGE_SIZE} bytes, downloaded {TRUNCATED_SIZE}"
        assert attempt["source_url"] == source_url
        assert attempt["final_url"] == source_url
        assert attempt["status"] == 200
        assert attempt["redirects"] == 0
        assert attempt["bytes_read"] == TRUNCATED_SIZE
        assert attempt["sha256"] == TRUNCATED_SHA256
