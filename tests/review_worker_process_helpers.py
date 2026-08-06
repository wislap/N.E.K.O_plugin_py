from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from tests.sqlite_process_helpers import REPOSITORY


def worker_environment(database: Path, *, proxy_port: int) -> dict[str, str]:
    proxy = f"http://127.0.0.1:{proxy_port}"
    return {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
        "ENVIRONMENT": "development",
        "REVIEW_JOB_RETRY_DELAY_SECONDS": "0",
        "PYTHONUNBUFFERED": "1",
        "HTTP_PROXY": proxy,
        "HTTPS_PROXY": proxy,
        "ALL_PROXY": proxy,
        "NO_PROXY": "127.0.0.1,localhost",
    }


def worker_command(worker_id: str) -> list[str]:
    return [
        sys.executable,
        "scripts/run_review_worker.py",
        "--worker-id",
        worker_id,
        "--once",
        "--heartbeat-seconds",
        "0.05",
        "--lease-seconds",
        "900",
    ]


def start_worker(
    database: Path,
    *,
    proxy_port: int,
    worker_id: str,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        worker_command(worker_id),
        cwd=REPOSITORY,
        env=worker_environment(database, proxy_port=proxy_port),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
