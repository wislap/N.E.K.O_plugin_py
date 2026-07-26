import json
import sqlite3
import subprocess
import sys


def test_legacy_auth_projection_audit_lists_candidates_without_mutating_database(tmp_path):
    database_path = tmp_path / "market.db"
    connection = sqlite3.connect(database_path)
    connection.executescript(
        """
        create table users (
            id integer primary key,
            username text not null,
            auth_user_id text,
            ory_subject text,
            deleted_at text
        );
        insert into users (id, username, auth_user_id, ory_subject, deleted_at) values
            (1, 'legacy', 'kratos-1', 'kratos-1', null),
            (2, 'canonical', 'auth-user-2', 'kratos-2', null),
            (3, 'deleted', 'kratos-3', 'kratos-3', '2026-01-01');
        """
    )
    connection.commit()
    before = database_path.read_bytes()

    result = subprocess.run(
        [
            sys.executable,
            "scripts/audit_legacy_auth_user_projections.py",
            "--database",
            str(database_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(result.stdout) == {
        "candidate_count": 1,
        "candidates": [
            {
                "legacy_subject_sha256": "bb3bd47abf6c",
                "market_user_id": 1,
                "username": "legacy",
            }
        ],
    }
    assert database_path.read_bytes() == before
