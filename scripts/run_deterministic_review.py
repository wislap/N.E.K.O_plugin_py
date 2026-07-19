#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal
from app.models.review_evidence import ReviewEvidenceStatus
from app.services.deterministic_review_job import DeterministicReviewJob
from app.services.deterministic_review_runner import (
    DeterministicReviewRunner,
    RunnerError,
)


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(
        description="Run isolated Ruff checks for one immutable submission snapshot.",
    )
    command.add_argument("--submission-id", type=int, required=True)
    command.add_argument("--snapshot-id", type=int, required=True)
    command.add_argument(
        "--run-id",
        default=None,
        help="Trusted orchestration run id; a random operator id is used when omitted.",
    )
    return command


async def run(args: argparse.Namespace) -> int:
    external_run_id = args.run_id or f"operator-{uuid4()}"
    runner = DeterministicReviewRunner()
    async with AsyncSessionLocal() as database:
        evidence = await DeterministicReviewJob(runner=runner).run(
            database,
            submission_id=args.submission_id,
            snapshot_id=args.snapshot_id,
            external_run_id=external_run_id,
        )
    print(
        json.dumps(
            {
                "evidence_run_id": evidence.id,
                "snapshot_id": evidence.snapshot_id,
                "external_run_id": evidence.external_run_id,
                "commit_sha": evidence.commit_sha,
                "status": evidence.status.value,
                "finding_count": len(evidence.findings),
            },
            sort_keys=True,
        )
    )
    if evidence.status is ReviewEvidenceStatus.PASSED:
        return 0
    if evidence.status is ReviewEvidenceStatus.FAILED:
        return 1
    return 2


def main() -> int:
    try:
        return asyncio.run(run(parser().parse_args()))
    except (RunnerError, ValueError) as error:
        print(f"review runner refused the request: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
