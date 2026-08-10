from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]


def test_backend_workflow_covers_all_backend_contracts():
    workflow = (
        REPOSITORY / ".github/workflows/deterministic-review-runner.yml"
    ).read_text(encoding="utf-8")

    for path_scope in ('"app/**"', '"tests/**"', '"alembic/**"'):
        assert workflow.count(path_scope) == 2
    assert "uv run pytest -q" in workflow
    assert "pg_stat_statements" in workflow
    assert (
        "test_postgresql_worker_skips_a_locked_job_and_claims_the_next_one"
        in workflow
    )
    assert "test_worker_marks_a_job_failed_when_result_persistence_fails" in workflow
    assert "tests/test_github_plugin_verification.py" not in workflow
