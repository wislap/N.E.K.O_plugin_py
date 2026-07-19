#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal
from app.services.deterministic_review_runner import DeterministicReviewRunner
from app.services.review_job_worker import MIN_REVIEW_JOB_LEASE, ReviewJobWorker


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(
        description="Claim and execute queued deterministic plugin review jobs.",
    )
    command.add_argument(
        "--worker-id",
        default=f"{socket.gethostname()}-{os.getpid()}",
    )
    command.add_argument("--poll-seconds", type=float, default=5.0)
    command.add_argument("--lease-seconds", type=int, default=900)
    command.add_argument(
        "--once",
        action="store_true",
        help="Process at most one queued job and exit.",
    )
    return command


async def run(args: argparse.Namespace) -> int:
    if args.poll_seconds <= 0:
        raise ValueError("poll seconds must be positive")
    if args.lease_seconds < int(MIN_REVIEW_JOB_LEASE.total_seconds()):
        raise ValueError("lease seconds must be at least 900")
    worker = ReviewJobWorker(
        runner=DeterministicReviewRunner(),
        lease_duration=timedelta(seconds=args.lease_seconds),
    )

    while True:
        async with AsyncSessionLocal() as database:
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
        if args.once:
            return 0
        if job is None:
            await asyncio.sleep(args.poll_seconds)


def main() -> int:
    try:
        return asyncio.run(run(parser().parse_args()))
    except (OSError, RuntimeError, ValueError) as error:
        print(f"review worker stopped: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
