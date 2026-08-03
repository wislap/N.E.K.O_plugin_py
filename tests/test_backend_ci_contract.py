from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]


def test_backend_workflow_covers_all_backend_contracts():
    workflow = (
        REPOSITORY / ".github/workflows/deterministic-review-runner.yml"
    ).read_text(encoding="utf-8")

    for path_scope in ('"app/**"', '"tests/**"', '"alembic/**"'):
        assert workflow.count(path_scope) == 2
    assert "uv run pytest -q" in workflow
    assert "tests/test_github_plugin_verification.py" not in workflow
