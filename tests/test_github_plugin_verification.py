import io
import json
import zipfile
from datetime import UTC, datetime

import httpx
import pytest

from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
from app.models.review_evidence import ReviewEvidenceStatus
from app.services.github_plugin_verification import (
    GitHubActionReviewRunner,
    GitHubPluginVerificationProvider,
    PluginVerificationState,
    PluginVerificationTarget,
)
from app.services.review_runner import ReviewTarget, TransientRunnerError

COMMIT = "a" * 40
VERIFIER_COMMIT = "b" * 40


def verification_evidence_archive() -> bytes:
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr(
            "market-evidence.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "mode": "verify",
                    "plugin_id": "demo",
                    "source_commit": COMMIT,
                    "workflow_run_id": 321,
                    "neko_repository": "Project-N-E-K-O/N.E.K.O",
                    "neko_commit": VERIFIER_COMMIT,
                }
            ),
        )
    return payload.getvalue()


def test_provider_accepts_a_successful_standard_workflow_for_the_exact_commit():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            assert request.url.params["head_sha"] == COMMIT
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 321,
                            "path": ".github/workflows/verify.yml@main",
                            "event": "push",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": COMMIT,
                            "html_url": "https://github.com/alice/n.e.k.o_plugin_demo/actions/runs/321",
                            "updated_at": "2026-08-02T12:30:00Z",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/actions/runs/321"):
            return httpx.Response(
                200,
                json={
                    "id": 321,
                    "referenced_workflows": [
                        {
                            "path": (
                                "Project-N-E-K-O/N.E.K.O/.github/workflows/"
                                "plugin-market-verify.yml@refs/heads/main"
                            ),
                            "sha": VERIFIER_COMMIT,
                            "ref": "refs/heads/main",
                        }
                    ],
                },
            )
        if request.url.path.endswith("/actions/runs/321/artifacts"):
            return httpx.Response(
                200,
                json={
                    "artifacts": [
                        {
                            "name": "demo-market-evidence",
                            "expired": False,
                            "archive_download_url": "https://api.github.com/artifacts/88/zip",
                        }
                    ]
                },
            )
        if request.url.path == "/artifacts/88/zip":
            return httpx.Response(200, content=verification_evidence_archive())
        return httpx.Response(404)

    provider = GitHubPluginVerificationProvider(
        token="test-token",
        transport=httpx.MockTransport(handler),
    )

    result = provider.verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.PASSED
    assert result.run_id == 321
    assert result.commit_sha == COMMIT
    assert result.verifier_revision == VERIFIER_COMMIT
    assert result.completed_at == datetime(2026, 8, 2, 12, 30, tzinfo=UTC)
    assert result.details_url.endswith("/actions/runs/321")


def test_provider_reports_a_completed_standard_workflow_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/actions/runs")
        return httpx.Response(
            200,
            json={
                "workflow_runs": [
                    {
                        "id": 654,
                        "path": ".github/workflows/verify.yml",
                        "event": "push",
                        "status": "completed",
                        "conclusion": "failure",
                        "head_sha": COMMIT,
                        "html_url": "https://github.com/alice/n.e.k.o_plugin_demo/actions/runs/654",
                        "updated_at": "2026-08-02T12:31:00Z",
                    }
                ]
            },
        )

    provider = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler),
    )
    result = provider.verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.run_id == 654
    assert result.failure_reason == "GitHub Actions verification concluded: failure"
    assert result.details_url.endswith("/actions/runs/654")
    assert result.completed_at == datetime(2026, 8, 2, 12, 31, tzinfo=UTC)


def test_provider_marks_github_server_errors_as_retryable():
    provider = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))
    )

    result = provider.verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.ERROR
    assert result.retryable is True
    assert result.failure_reason == "GitHub Actions verification is temporarily unavailable"


def test_review_runner_turns_a_successful_run_into_plugin_verification_evidence():
    class PassingProvider:
        def verify(self, target):
            assert target.commit_sha == COMMIT
            return type("Result", (), {
                "state": PluginVerificationState.PASSED,
                "commit_sha": COMMIT,
                "run_id": 321,
                "details_url": "https://github.com/alice/demo/actions/runs/321",
                "verifier_revision": VERIFIER_COMMIT,
                "completed_at": datetime(2026, 8, 2, 12, 30, tzinfo=UTC),
                "failure_reason": None,
                "retryable": False,
            })()

    report = GitHubActionReviewRunner(provider=PassingProvider()).run(
        ReviewTarget(
            submission_id=1,
            snapshot_id=2,
            repo_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
        ),
        external_run_id="ignored-worker-attempt",
    )

    assert report.check_id == PLUGIN_VERIFY_CHECK_ID
    assert report.provider == "github-actions"
    assert report.external_run_id == "321"
    assert report.status is ReviewEvidenceStatus.PASSED
    assert report.config_version == f"neko-verifier:{VERIFIER_COMMIT}"


def test_review_runner_retries_while_the_workflow_is_not_complete():
    class PendingProvider:
        def verify(self, target):
            return type("Result", (), {
                "state": PluginVerificationState.PENDING,
                "failure_reason": None,
                "retryable": True,
            })()

    with pytest.raises(TransientRunnerError, match="not completed"):
        GitHubActionReviewRunner(provider=PendingProvider()).run(
            ReviewTarget(1, 2, "https://github.com/alice/demo", COMMIT),
            external_run_id="attempt",
        )
