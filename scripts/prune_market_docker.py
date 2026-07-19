#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess


def commands(*, retention_hours: int, keep_storage: str) -> list[list[str]]:
    until = f"until={retention_hours}h"
    return [[
        "docker", "builder", "prune", "--force",
        "--filter", until,
        "--keep-storage", keep_storage,
    ]]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Bounded Market Docker cleanup; defaults to a dry run.",
    )
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--retention-hours", type=int, default=168)
    parser.add_argument("--keep-storage", default="4GB")
    args = parser.parse_args()
    if args.retention_hours < 24:
        parser.error("retention-hours must be at least 24")
    planned = commands(
        retention_hours=args.retention_hours,
        keep_storage=args.keep_storage,
    )
    if not args.apply:
        print(json.dumps({"dry_run": True, "commands": planned}, ensure_ascii=False))
        return 0
    for command in planned:
        subprocess.run(command, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
