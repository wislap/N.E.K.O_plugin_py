#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal
from app.services.review_maintenance_service import review_maintenance_service


async def run(*, apply: bool) -> int:
    async with AsyncSessionLocal() as database:
        result = await review_maintenance_service.cleanup(database, dry_run=not apply)
    print(json.dumps(result.__dict__, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Prune expired plugin review history.")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
