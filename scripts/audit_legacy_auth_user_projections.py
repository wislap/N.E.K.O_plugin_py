#!/usr/bin/env python3
"""List Market users whose Auth User projection still contains a legacy identity."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    return parser.parse_args()


def main() -> None:
    database_path = parse_args().database.resolve(strict=True)
    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            """
            select id, username, ory_subject
              from users
             where deleted_at is null
               and auth_user_id is not null
               and ory_subject is not null
               and auth_user_id = ory_subject
             order by id
            """
        ).fetchall()
    finally:
        connection.close()

    candidates = [
        {
            "market_user_id": row["id"],
            "username": row["username"],
            "legacy_subject_sha256": hashlib.sha256(
                row["ory_subject"].encode("utf-8")
            ).hexdigest()[:12],
        }
        for row in rows
    ]
    print(
        json.dumps(
            {
                "candidate_count": len(candidates),
                "candidates": candidates,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
