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


def verification_evidence_archive(*, run_attempt: int) -> bytes:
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
                    "workflow_run_attempt": run_attempt,
                    "neko_repository": "Project-N-E-K-O/N.E.K.O",
                    "neko_commit": VERIFIER_COMMIT,
                }
            ),
        )
    return payload.getvalue()


@pytest.mark.parametrize(
    ("evidence_attempt", "expected_state"),
    [
        (2, PluginVerificationState.PASSED),
        (1, PluginVerificationState.FAILED),
    ],
)
def test_provider_binds_standard_workflow_evidence_to_the_exact_run_attempt(
    evidence_attempt: int,
    expected_state: PluginVerificationState,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            assert request.url.params["head_sha"] == COMMIT
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 321,
                            "run_attempt": 2,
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
            return httpx.Response(
                200,
                content=verification_evidence_archive(run_attempt=evidence_attempt),
            )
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

    assert result.state is expected_state
    assert result.run_id == 321
    assert result.run_attempt == 2
    assert result.commit_sha == COMMIT
    assert result.completed_at == datetime(2026, 8, 2, 12, 30, tzinfo=UTC)
    assert result.details_url.endswith("/actions/runs/321")
    if expected_state is PluginVerificationState.PASSED:
        assert result.verifier_revision == VERIFIER_COMMIT
    else:
        assert result.failure_reason == (
            "GitHub Actions verification evidence is invalid"
        )
        assert result.diagnostic_code == "workflow_evidence_mismatch"


def test_provider_reports_a_completed_standard_workflow_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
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
        assert request.url.path.endswith("/actions/runs/654")
        return httpx.Response(
            200,
            json={
                "referenced_workflows": [
                    {
                        "path": (
                            "Project-N-E-K-O/N.E.K.O/.github/workflows/"
                            "plugin-market-verify.yml@refs/heads/main"
                        ),
                        "sha": VERIFIER_COMMIT,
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
    assert result.diagnostic_code == "workflow_failed"
    assert result.details_url.endswith("/actions/runs/654")
    assert result.completed_at == datetime(2026, 8, 2, 12, 31, tzinfo=UTC)


@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_provider_identifies_a_custom_verify_workflow_as_nonstandard(
    conclusion: str,
):
    """A green custom workflow is not trusted standard verification evidence."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 322,
                            "run_attempt": 1,
                            "path": ".github/workflows/verify.yml@main",
                            "event": "push",
                            "status": "completed",
                            "conclusion": conclusion,
                            "head_sha": COMMIT,
                            "html_url": "https://github.com/alice/demo/actions/runs/322",
                            "updated_at": "2026-08-09T14:08:17Z",
                        }
                    ]
                },
            )
        assert request.url.path.endswith("/actions/runs/322")
        return httpx.Response(200, json={"id": 322, "referenced_workflows": []})

    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler),
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.diagnostic_code == "workflow_not_standard"
    assert result.failure_reason == (
        "workflow did not call the standard N.E.K.O verifier"
    )
    assert result.details_url.endswith("/actions/runs/322")


def test_provider_identifies_a_missing_standard_evidence_artifact():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 323,
                            "run_attempt": 1,
                            "path": ".github/workflows/verify.yml@main",
                            "event": "push",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": COMMIT,
                            "html_url": "https://github.com/alice/demo/actions/runs/323",
                            "updated_at": "2026-08-09T14:09:17Z",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/actions/runs/323"):
            return httpx.Response(
                200,
                json={
                    "referenced_workflows": [
                        {
                            "path": (
                                "Project-N-E-K-O/N.E.K.O/.github/workflows/"
                                "plugin-market-verify.yml@refs/heads/main"
                            ),
                            "sha": VERIFIER_COMMIT,
                        }
                    ]
                },
            )
        assert request.url.path.endswith("/actions/runs/323/artifacts")
        return httpx.Response(200, json={"artifacts": []})

    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler),
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.diagnostic_code == "workflow_evidence_missing"
    assert result.failure_reason == (
        "standard verification evidence artifact is missing"
    )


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


def test_provider_reports_missing_standard_workflow_without_retrying():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": []})
        assert request.url.path.endswith("/actions/workflows/verify.yml")
        return httpx.Response(404)

    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler)
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.retryable is False
    assert result.diagnostic_code == "workflow_missing"
    assert result.failure_reason == "仓库缺少标准 .github/workflows/verify.yml"


def test_provider_reports_an_active_run_as_retryable_with_its_url():
    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 777,
                            "path": ".github/workflows/verify.yml@main",
                            "event": "push",
                            "status": "in_progress",
                            "conclusion": None,
                            "head_sha": COMMIT,
                            "html_url": "https://github.com/alice/demo/actions/runs/777",
                            "updated_at": "2026-08-02T12:32:00Z",
                        }
                    ]
                },
            )
        )
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.PENDING
    assert result.retryable is True
    assert result.run_id == 777
    assert result.details_url.endswith("/actions/runs/777")
    assert result.diagnostic_code == "workflow_running"
    assert result.failure_reason == "GitHub Actions 正在运行"


def test_provider_does_not_let_an_older_success_hide_a_newer_active_run():
    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 778,
                            "path": ".github/workflows/verify.yml@main",
                            "event": "workflow_dispatch",
                            "status": "in_progress",
                            "conclusion": None,
                            "head_sha": COMMIT,
                            "html_url": "https://github.com/alice/demo/actions/runs/778",
                            "updated_at": "2026-08-02T12:33:00Z",
                        },
                        {
                            "id": 777,
                            "path": ".github/workflows/verify.yml@main",
                            "event": "push",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": COMMIT,
                            "html_url": "https://github.com/alice/demo/actions/runs/777",
                            "updated_at": "2026-08-02T12:32:00Z",
                        },
                    ]
                },
            )
        )
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.PENDING
    assert result.run_id == 778
    assert result.diagnostic_code == "workflow_running"


def test_provider_does_not_let_an_older_success_hide_a_newer_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs/779"):
            return httpx.Response(
                200,
                json={
                    "referenced_workflows": [
                        {
                            "path": (
                                "Project-N-E-K-O/N.E.K.O/.github/workflows/"
                                "plugin-market-verify.yml@refs/heads/main"
                            ),
                            "sha": VERIFIER_COMMIT,
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "workflow_runs": [
                    {
                        "id": 779,
                        "path": ".github/workflows/verify.yml@main",
                        "event": "workflow_dispatch",
                        "status": "completed",
                        "conclusion": "failure",
                        "head_sha": COMMIT,
                        "html_url": "https://github.com/alice/demo/actions/runs/779",
                        "updated_at": "2026-08-02T12:34:00Z",
                    },
                    {
                        "id": 777,
                        "path": ".github/workflows/verify.yml@main",
                        "event": "push",
                        "status": "completed",
                        "conclusion": "success",
                        "head_sha": COMMIT,
                        "html_url": "https://github.com/alice/demo/actions/runs/777",
                        "updated_at": "2026-08-02T12:32:00Z",
                    },
                ]
            },
        )

    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler)
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.run_id == 779
    assert result.failure_reason == "GitHub Actions verification concluded: failure"
    assert result.diagnostic_code == "workflow_failed"


def test_provider_waits_when_standard_workflow_has_not_run_for_commit():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": []})
        return httpx.Response(200, json={"state": "active"})

    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler)
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.PENDING
    assert result.retryable is True
    assert result.diagnostic_code == "workflow_not_run"
    assert result.failure_reason == "标准验证 workflow 尚未为当前 commit 运行"


def test_provider_reports_a_disabled_standard_workflow_without_retrying():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": []})
        return httpx.Response(200, json={"state": "disabled_manually"})

    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(handler)
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.retryable is False
    assert result.diagnostic_code == "workflow_disabled"
    assert result.failure_reason == "标准验证 workflow 已被禁用"


def test_provider_uses_github_rate_limit_reset_for_retry_time():
    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403,
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "1785686400",
                },
            )
        )
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.ERROR
    assert result.retryable is True
    assert result.diagnostic_code == "github_rate_limited"
    assert result.failure_reason == "GitHub API 请求额度已用尽"
    assert result.retry_at == datetime(2026, 8, 2, 16, 0, tzinfo=UTC)


def test_provider_keeps_retrying_when_github_rate_limit_reset_is_invalid():
    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403,
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "not-a-timestamp",
                },
            )
        )
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.ERROR
    assert result.retryable is True
    assert result.diagnostic_code == "github_rate_limited"
    assert result.retry_at is None


def test_provider_uses_retry_after_for_github_secondary_rate_limits():
    now = datetime(2026, 8, 2, 15, 0, tzinfo=UTC)
    result = GitHubPluginVerificationProvider(
        clock=lambda: now,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403,
                headers={"Retry-After": "120"},
                json={"message": "You have exceeded a secondary rate limit."},
            )
        ),
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.ERROR
    assert result.retryable is True
    assert result.diagnostic_code == "github_rate_limited"
    assert result.retry_at == datetime(2026, 8, 2, 15, 2, tzinfo=UTC)


def test_provider_prefers_retry_after_when_both_rate_limit_headers_exist():
    now = datetime(2026, 8, 2, 15, 0, tzinfo=UTC)
    result = GitHubPluginVerificationProvider(
        clock=lambda: now,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403,
                headers={
                    "Retry-After": "120",
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "1785686400",
                },
            )
        ),
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.retry_at == datetime(2026, 8, 2, 15, 2, tzinfo=UTC)


def test_provider_does_not_retry_rejected_github_requests():
    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(lambda request: httpx.Response(422))
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.retryable is False
    assert result.diagnostic_code == "github_request_rejected"
    assert result.failure_reason == "GitHub 拒绝了验证请求，请检查仓库访问权限"


def test_provider_does_not_mistake_a_permission_error_for_rate_limiting():
    result = GitHubPluginVerificationProvider(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403,
                json={"message": "Resource not accessible by integration"},
            )
        )
    ).verify(
        PluginVerificationTarget(
            repository_url="https://github.com/alice/n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            plugin_id="demo",
        )
    )

    assert result.state is PluginVerificationState.FAILED
    assert result.retryable is False
    assert result.diagnostic_code == "github_request_rejected"


def test_review_runner_turns_a_successful_run_into_plugin_verification_evidence():
    class PassingProvider:
        def verify(self, target):
            assert target.commit_sha == COMMIT
            return type("Result", (), {
                "state": PluginVerificationState.PASSED,
                "commit_sha": COMMIT,
                "run_id": 321,
                "run_attempt": 2,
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
    assert report.external_run_id == "321:2"
    assert report.status is ReviewEvidenceStatus.PASSED
    assert report.config_version == f"neko-verifier:{VERIFIER_COMMIT}"


def test_review_runner_preserves_completed_failure_diagnostic_in_evidence():
    class NonStandardProvider:
        def verify(self, target):
            return type("Result", (), {
                "state": PluginVerificationState.FAILED,
                "commit_sha": target.commit_sha,
                "run_id": 322,
                "run_attempt": 1,
                "details_url": "https://github.com/alice/demo/actions/runs/322",
                "verifier_revision": None,
                "completed_at": datetime(2026, 8, 9, 14, 8, tzinfo=UTC),
                "failure_reason": "workflow did not call the standard verifier",
                "diagnostic_code": "workflow_not_standard",
                "retryable": False,
            })()

    report = GitHubActionReviewRunner(provider=NonStandardProvider()).run(
        ReviewTarget(1, 2, "https://github.com/alice/demo", COMMIT),
        external_run_id="ignored-worker-attempt",
    )

    assert report.status is ReviewEvidenceStatus.FAILED
    assert report.external_run_id == "322:1"
    assert report.diagnostic_code == "workflow_not_standard"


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
