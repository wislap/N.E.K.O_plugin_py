#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal
from app.services.deterministic_review_runner import DeterministicReviewRunner
from app.services.deterministic_review_runner import ReviewRunnerConfig
from app.services.review_job_worker import MIN_REVIEW_JOB_LEASE, ReviewJobWorker
from app.services.review_runtime_cleanup import ReviewRuntimeCleaner
from app.services.review_worker_presence_service import (
    ReviewWorkerPresenceService,
    review_worker_presence_service,
)


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(
        description="Claim and execute queued deterministic plugin review jobs.",
    )
    command.add_argument(
        "--worker-id",
        default=os.environ.get("REVIEW_WORKER_ID")
        or f"{socket.gethostname()}-review-worker",
    )
    command.add_argument("--poll-seconds", type=float, default=5.0)
    command.add_argument("--heartbeat-seconds", type=float, default=15.0)
    command.add_argument("--lease-seconds", type=int, default=900)
    command.add_argument(
        "--workspace-root",
        default=os.environ.get("REVIEW_WORKSPACE_ROOT"),
        help="Worker-local absolute directory used for disposable checkouts.",
    )
    command.add_argument(
        "--docker-workspace-root",
        default=os.environ.get("REVIEW_DOCKER_WORKSPACE_ROOT"),
        help="Matching absolute host directory visible to the Docker daemon.",
    )
    command.add_argument(
        "--once",
        action="store_true",
        help="Process at most one queued job and exit.",
    )
    return command


def install_shutdown_handlers(stop_event: asyncio.Event) -> tuple[signal.Signals, ...]:
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    for shutdown_signal in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(shutdown_signal, stop_event.set)
        except NotImplementedError:
            continue
        installed.append(shutdown_signal)
    return tuple(installed)


async def run(
    args: argparse.Namespace,
    *,
    worker: ReviewJobWorker | None = None,
    session_factory: Callable[[], AbstractAsyncContextManager[Any]] = AsyncSessionLocal,
    stop_event: asyncio.Event | None = None,
    presence_service: ReviewWorkerPresenceService = review_worker_presence_service,
) -> int:
    if args.poll_seconds <= 0:
        raise ValueError("poll seconds must be positive")
    if args.lease_seconds < int(MIN_REVIEW_JOB_LEASE.total_seconds()):
        raise ValueError("lease seconds must be at least 900")
    if args.heartbeat_seconds <= 0:
        raise ValueError("heartbeat seconds must be positive")
    workspace_root = Path(args.workspace_root) if args.workspace_root else None
    docker_workspace_root = (
        Path(args.docker_workspace_root) if args.docker_workspace_root else None
    )
    if workspace_root is not None and worker is None:
        cleanup = ReviewRuntimeCleaner().cleanup(
            workspace_root,
            docker_workspace_root=docker_workspace_root,
        )
        print(
            json.dumps(
                {
                    "runtime_cleanup": {
                        "removed_workspaces": cleanup.removed_workspace_count,
                        "removed_containers": cleanup.removed_container_count,
                    }
                },
                sort_keys=True,
            ),
            flush=True,
        )
    worker = worker or ReviewJobWorker(
        runner=DeterministicReviewRunner(
            config=ReviewRunnerConfig(
                workspace_root=workspace_root,
                docker_workspace_root=docker_workspace_root,
            )
        ),
        lease_duration=timedelta(seconds=args.lease_seconds),
    )
    owns_stop_event = stop_event is None
    stop_event = stop_event or asyncio.Event()
    installed_signals = install_shutdown_handlers(stop_event) if owns_stop_event else ()
    async with session_factory() as database:
        registration = await presence_service.register(
            database,
            worker_id=args.worker_id,
            now=datetime.now(UTC),
        )
    heartbeat_stop = asyncio.Event()
    heartbeat_task = asyncio.create_task(
        heartbeat_loop(
            worker=worker,
            worker_id=args.worker_id,
            incarnation_id=registration.incarnation_id,
            heartbeat_seconds=args.heartbeat_seconds,
            session_factory=session_factory,
            presence_service=presence_service,
            stop_event=heartbeat_stop,
        )
    )

    try:
        while not stop_event.is_set():
            if heartbeat_task.done():
                heartbeat_task.result()
            async with session_factory() as database:
                job = await worker.run_once(database, worker_id=args.worker_id)
            if job is not None:
                print(
                    json.dumps(
                        {
                            "job_id": job.id,
                            "snapshot_id": job.snapshot_id,
                            "status": job.status.value,
                            "attempt_count": job.attempt_count,
                            "evidence_run_id": job.evidence_run_id,
                        },
                        sort_keys=True,
                    ),
                    flush=True,
                )
            if args.once or stop_event.is_set():
                return 0
            if job is None:
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=args.poll_seconds,
                    )
                except TimeoutError:
                    pass
        return 0
    finally:
        heartbeat_stop.set()
        heartbeat_error: BaseException | None = None
        try:
            await heartbeat_task
        except BaseException as error:
            heartbeat_error = error
        try:
            async with session_factory() as database:
                await presence_service.mark_offline(
                    database,
                    worker_id=args.worker_id,
                    incarnation_id=registration.incarnation_id,
                    now=datetime.now(UTC),
                )
        finally:
            if owns_stop_event:
                loop = asyncio.get_running_loop()
                for installed_signal in installed_signals:
                    loop.remove_signal_handler(installed_signal)
        if heartbeat_error is not None:
            raise heartbeat_error


async def heartbeat_loop(
    *,
    worker: ReviewJobWorker,
    worker_id: str,
    incarnation_id: str,
    heartbeat_seconds: float,
    session_factory: Callable[[], AbstractAsyncContextManager[Any]],
    presence_service: ReviewWorkerPresenceService,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        async with session_factory() as database:
            await presence_service.heartbeat(
                database,
                worker_id=worker_id,
                incarnation_id=incarnation_id,
                current_job_id=worker.current_job_id,
                now=datetime.now(UTC),
            )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=heartbeat_seconds)
        except TimeoutError:
            pass


def main() -> int:
    try:
        return asyncio.run(run(parser().parse_args()))
    except (OSError, RuntimeError, ValueError) as error:
        print(f"review worker stopped: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
