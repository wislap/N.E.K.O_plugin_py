"""Real-process SQLite WAL durability coverage for the Market backend.

The test drives two independent uvicorn processes through HTTP.  A local HTTP
server stands in only for the external Ory and Auth Domain boundaries.  Direct
SQLite access is limited to pinning/inspecting the WAL and post-run database
health checks, which have no public Market API representation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast

import httpx

from app.services.readiness_service import expected_migration_heads
from tests.sqlite_process_helpers import REPOSITORY, migrate_to_head

AUTH_USER_ID = "auth-user-backend-wal-restart"
ACCESS_TOKEN = "backend-wal-restart-token"
PLUGIN_SLUG = "wal_restart"


class _ExternalAuthServer(ThreadingHTTPServer):
    daemon_threads = True
    base_url: str


class _ExternalAuthHandler(BaseHTTPRequestHandler):
    server_version = "MarketRestartBoundary/1.0"

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler contract
        if self.path == f"/internal/authorization/access/market/{AUTH_USER_ID}":
            self._json_response(
                {
                    "applicationCode": "market",
                    "authUserId": AUTH_USER_ID,
                    "permissions": [],
                }
            )
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler contract
        body = self._request_body()
        server = cast(_ExternalAuthServer, self.server)
        if self.path == "/admin/oauth2/introspect":
            self._json_response(
                {
                    "active": True,
                    "sub": AUTH_USER_ID,
                    "scope": "openid email profile",
                    "client_id": "neko-plugin-market-web-dev",
                    "iss": f"{server.base_url}/",
                    "ext": {
                        "sub": AUTH_USER_ID,
                        "auth_user_id": AUTH_USER_ID,
                        "identity_id": "kratos-backend-wal-restart",
                        "email": "backend-wal-restart@example.com",
                        "email_verified": True,
                        "name": "Backend WAL Restart User",
                        "preferred_username": "backend-wal-restart-user",
                    },
                }
            )
            return
        if self.path == "/internal/identity/query":
            request = json.loads(body)
            fields = request["fields"]
            projection: dict[str, Any] = {}
            for field in fields:
                projection[field] = {
                    "state": "active",
                    "username": "backend-wal-restart-user",
                    "email": "backend-wal-restart@example.com",
                    "email_verified": True,
                }[field]
            self._json_response(
                {"users": {AUTH_USER_ID: projection}, "missing": []}
            )
            return
        self.send_error(404)

    def log_message(self, _format: str, *args: object) -> None:
        del args

    def _request_body(self) -> bytes:
        length = int(self.headers.get("content-length", "0"))
        return self.rfile.read(length)

    def _json_response(self, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def _reserved_listener() -> socket.socket:
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    return listener


def _backend_environment(database: Path, external_base_url: str) -> dict[str, str]:
    return {
        **os.environ,
        "ENVIRONMENT": "development",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
        "DEV_AUTO_CREATE_TABLES": "false",
        "ORY_HYDRA_ADMIN_URL": external_base_url,
        "ORY_HYDRA_PUBLIC_URL": external_base_url,
        "ORY_ISSUER": f"{external_base_url}/",
        "AUTH_DOMAIN_SERVICE_URL": external_base_url,
        "REVIEW_AUTO_ENQUEUE_ON_SUBMIT": "false",
        "PYTHONUNBUFFERED": "1",
        "NO_PROXY": "127.0.0.1,localhost",
    }


def _start_backend(
    database: Path,
    *,
    external_base_url: str,
    listener: socket.socket,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--fd",
            str(listener.fileno()),
            "--log-level",
            "warning",
        ],
        cwd=REPOSITORY,
        env=_backend_environment(database, external_base_url),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        pass_fds=(listener.fileno(),),
    )


def _wait_until_ready(process: subprocess.Popen[str], base_url: str) -> None:
    deadline = time.monotonic() + 15
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stdout, stderr = process.communicate(timeout=2)
            raise AssertionError(
                f"backend exited before readiness ({process.returncode})\n"
                f"stdout:\n{stdout}\nstderr:\n{stderr}"
            )
        try:
            response = httpx.get(f"{base_url}/ready", timeout=0.5)
            if response.status_code == 200:
                payload = response.json()
                assert payload == {
                    "status": "ready",
                    "checks": {
                        "database": "ok",
                        "migrations": "ok",
                        "writable": "ok",
                    },
                }
                return
        except (httpx.HTTPError, ValueError) as error:
            last_error = error
        time.sleep(0.05)
    raise AssertionError(f"backend was not ready within 15 seconds: {last_error!r}")


def _stop_backend(process: subprocess.Popen[str], *, abruptly: bool) -> int:
    if process.poll() is None:
        if abruptly:
            process.kill()
        else:
            process.terminate()
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=5)
    assert process.returncode is not None
    return process.returncode


def _wal_committed_frame_count(database: Path) -> int:
    wal = Path(f"{database}-wal")
    contents = wal.read_bytes()
    assert len(contents) > 32, "expected committed writes in the SQLite WAL"
    magic = int.from_bytes(contents[0:4], "big")
    assert magic in {0x377F0682, 0x377F0683}
    page_size = int.from_bytes(contents[8:12], "big") or 65_536
    frame_size = 24 + page_size
    frame_bytes = len(contents) - 32
    assert frame_bytes % frame_size == 0
    frame_count = frame_bytes // frame_size
    committed_frames = sum(
        int.from_bytes(
            contents[
                32 + index * frame_size + 4 : 40 + index * frame_size
            ],
            "big",
        )
        > 0
        for index in range(frame_count)
    )
    assert committed_frames > 0
    return committed_frames


def _assert_database_health(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        revisions = {
            row[0]
            for row in connection.execute("SELECT version_num FROM alembic_version")
        }
    assert revisions == expected_migration_heads()


def test_committed_auth_user_and_submission_survive_backend_wal_restart(
    tmp_path: Path,
) -> None:
    database = tmp_path / "backend-wal-restart.sqlite3"
    migrate_to_head(database)
    backend_listener = _reserved_listener()
    backend_port = int(backend_listener.getsockname()[1])
    first: subprocess.Popen[str] | None = None
    second: subprocess.Popen[str] | None = None

    external = _ExternalAuthServer(("127.0.0.1", 0), _ExternalAuthHandler)
    external.base_url = f"http://127.0.0.1:{external.server_address[1]}"
    external_thread = threading.Thread(target=external.serve_forever, daemon=True)
    external_thread.start()

    # Pin a pre-write read snapshot so the committed frames remain physically
    # present in the WAL while the first backend process is killed.
    wal_guard = sqlite3.connect(database)
    wal_guard.execute("PRAGMA journal_mode=WAL")
    wal_guard.execute("BEGIN")
    wal_guard.execute("SELECT COUNT(*) FROM alembic_version").fetchone()

    try:
        first = _start_backend(
            database,
            external_base_url=external.base_url,
            listener=backend_listener,
        )
        base_url = f"http://127.0.0.1:{backend_port}"
        _wait_until_ready(first, base_url)

        created = httpx.post(
            f"{base_url}/api/v1/review/submissions/drafts",
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            json={
                "repo_url": (
                    "https://github.com/Project-N-E-K-O/"
                    "n.e.k.o_plugin_wal_restart"
                ),
                "plugin_name": "Backend WAL Restart Plugin",
                "plugin_slug": PLUGIN_SLUG,
                "description": "Committed through the first backend process.",
                "submitted_ref": "main",
                "resolved_commit": "a" * 40,
            },
            timeout=5,
        )
        assert created.status_code == 201, created.text
        created_payload = created.json()
        assert created_payload["id"] == 1
        assert created_payload["status"] == "draft"
        assert created_payload["current_snapshot"]["plugin_slug"] == PLUGIN_SLUG
        committed_frames_before_restart = _wal_committed_frame_count(database)

        first_returncode = _stop_backend(first, abruptly=True)
        assert first_returncode == -signal.SIGKILL
        first = None
        assert _wal_committed_frame_count(database) == (
            committed_frames_before_restart
        )

        second = _start_backend(
            database,
            external_base_url=external.base_url,
            listener=backend_listener,
        )
        _wait_until_ready(second, base_url)

        current_user = httpx.get(
            f"{base_url}/api/v1/auth/me",
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            timeout=5,
        )
        assert current_user.status_code == 200, current_user.text
        current_user_payload = current_user.json()
        assert current_user_payload["id"] == 1
        assert current_user_payload["username"] == "backend-wal-restart-user"
        assert current_user_payload["email"] == "backend-wal-restart@example.com"
        assert current_user_payload["email_verified"] is True

        detail = httpx.get(
            f"{base_url}/api/v1/review/submissions/1",
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            timeout=5,
        )
        assert detail.status_code == 200, detail.text
        payload = detail.json()
        assert payload["id"] == 1
        assert payload["status"] == "draft"
        assert payload["current_snapshot"]["plugin_name"] == (
            "Backend WAL Restart Plugin"
        )
        assert payload["current_snapshot"]["plugin_slug"] == PLUGIN_SLUG
        assert payload["current_snapshot"]["resolved_commit"] == "a" * 40
        assert [event["event_type"] for event in payload["events"]] == [
            "draft_created"
        ]

        mine = httpx.get(
            f"{base_url}/api/v1/review/submissions/mine",
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            timeout=5,
        )
        assert mine.status_code == 200, mine.text
        mine_payload = mine.json()
        assert mine_payload["total"] == 1
        assert [item["id"] for item in mine_payload["items"]] == [1]
        assert [
            item["current_snapshot"]["plugin_slug"]
            for item in mine_payload["items"]
        ] == [PLUGIN_SLUG]
    finally:
        if first is not None:
            _stop_backend(first, abruptly=True)
        if second is not None:
            _stop_backend(second, abruptly=False)
        wal_guard.rollback()
        wal_guard.close()
        external.shutdown()
        external.server_close()
        external_thread.join(timeout=5)
        backend_listener.close()

    _assert_database_health(database)
