from datetime import UTC, datetime
from pathlib import Path
import sys

import httpx
import pytest

from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.services.deterministic_review_runner import (
    CommandTimeoutError,
    CommandResult,
    DeterministicReviewRunner,
    GitHubRepositoryInspector,
    ReviewRunnerConfig,
    ReviewTarget,
    RunnerError,
    TransientRunnerError,
    run_command,
)


COMMIT = "a" * 40
RUFF_IMAGE = (
    "ghcr.io/astral-sh/ruff@"
    "sha256:d45e9732163e5397a2140f104ec4e67d822a151114927183bf44a9b7a0bb5f12"
)


class FakeExecutor:
    def __init__(
        self,
        *,
        ruff_result: CommandResult,
        checked_out_commit: str = COMMIT,
        ruff_error: RunnerError | None = None,
        cleanup_result: CommandResult | None = None,
        checkout_result: CommandResult | None = None,
        checkout_error: RunnerError | None = None,
    ):
        self.ruff_result = ruff_result
        self.checked_out_commit = checked_out_commit
        self.ruff_error = ruff_error
        self.cleanup_result = cleanup_result or CommandResult(0, "", "")
        self.checkout_result = checkout_result
        self.checkout_error = checkout_error
        self.calls: list[tuple[list[str], Path | None, int]] = []

    def __call__(
        self,
        args: list[str],
        *,
        cwd: Path | None,
        timeout_seconds: int,
        max_stdout_bytes: int,
        max_stderr_bytes: int,
    ) -> CommandResult:
        del max_stdout_bytes, max_stderr_bytes
        self.calls.append((args, cwd, timeout_seconds))
        if args[:2] == ["git", "init"]:
            assert cwd is not None
            cwd.mkdir(parents=True, exist_ok=True)
        if args[-2:] == ["rev-parse", "HEAD"]:
            return CommandResult(0, f"{self.checked_out_commit}\n", "")
        if "fetch" in args:
            if self.checkout_error is not None:
                raise self.checkout_error
            if self.checkout_result is not None:
                return self.checkout_result
        if args[:2] == ["docker", "run"] and self.ruff_error is not None:
            raise self.ruff_error
        if args[:2] == ["docker", "run"]:
            return self.ruff_result
        if args[:3] == ["docker", "rm", "--force"]:
            return self.cleanup_result
        return CommandResult(0, "", "")


class FakeRepositoryInspector:
    def __init__(self, error: RunnerError | None = None):
        self.error = error
        self.calls: list[dict[str, object]] = []

    def __call__(self, **kwargs: object) -> None:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error


def target(repo_url: str = "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_demo") -> ReviewTarget:
    return ReviewTarget(
        submission_id=17,
        snapshot_id=29,
        repo_url=repo_url,
        commit_sha=COMMIT,
    )


def runner(
    executor: FakeExecutor,
    inspector: FakeRepositoryInspector | None = None,
    *,
    config: ReviewRunnerConfig | None = None,
) -> DeterministicReviewRunner:
    return DeterministicReviewRunner(
        executor=executor,
        repository_inspector=inspector or FakeRepositoryInspector(),
        config=config or ReviewRunnerConfig(ruff_image=RUFF_IMAGE),
        clock=lambda: datetime(2026, 7, 19, 7, 30, tzinfo=UTC),
    )


def test_runner_checks_out_exact_commit_and_maps_ruff_findings_in_a_locked_container():
    executor = FakeExecutor(
        ruff_result=CommandResult(
            1,
            """[
              {
                "code": "F401",
                "message": "`os` imported but unused",
                "filename": "/workspace/plugin/main.py",
                "location": {"row": 4, "column": 1},
                "end_location": {"row": 4, "column": 10}
              }
            ]""",
            "",
        )
    )

    report = runner(executor).run(target(), external_run_id="manual-20260719-001")

    assert report.source is ReviewEvidenceSource.DETERMINISTIC
    assert report.status is ReviewEvidenceStatus.FAILED
    assert report.provider == "market-ruff-runner"
    assert report.external_run_id == "manual-20260719-001"
    assert report.commit_sha == COMMIT
    assert report.completed_at == datetime(2026, 7, 19, 7, 30, tzinfo=UTC)
    assert report.config_version == (
        "ruff-0.12.4-bundle-sha256:"
        "88be4bc0498dfbf58700bbc8c83cc428e52b7f53a6b15d85d94353d37cdca995"
    )
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.tool == "ruff"
    assert finding.rule_id == "F401"
    assert finding.severity is ReviewCommentSeverity.MINOR
    assert finding.target_path == "plugin/main.py"
    assert finding.start_line == 4
    assert finding.end_line == 4
    assert finding.message == "`os` imported but unused"
    assert finding.fingerprint == (
        "dbc125e3dc24f0bd9f5c6697486cd7172e449b13694faf14b0c7964bd9c48601"
    )

    fetch = next(call[0] for call in executor.calls if "fetch" in call[0])
    assert fetch[-1] == COMMIT
    docker = next(call[0] for call in executor.calls if call[0][0] == "docker")
    for required in (
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=64",
        "--memory=512m",
        "--cpus=1",
        "--user=65534:65534",
        RUFF_IMAGE,
        "--isolated",
        "--target-version=py311",
        "--line-length=120",
        "--select=E4,E7,E9,F,I",
        "--exclude=.git",
        "--no-respect-gitignore",
        "--ignore-noqa",
        "--no-cache",
    ):
        assert required in docker


def test_runner_records_a_pass_when_ruff_returns_no_findings():
    executor = FakeExecutor(ruff_result=CommandResult(0, "[]", ""))

    report = runner(executor).run(target(), external_run_id="manual-20260719-002")

    assert report.status is ReviewEvidenceStatus.PASSED
    assert report.findings == ()


def test_runner_maps_an_isolated_worker_workspace_to_the_docker_host(tmp_path: Path):
    executor = FakeExecutor(ruff_result=CommandResult(0, "[]", ""))
    container_root = tmp_path / "worker-workspaces"
    container_root.mkdir()
    host_root = Path("/srv/neko-market-review-workspaces")

    report = runner(
        executor,
        config=ReviewRunnerConfig(
            ruff_image=RUFF_IMAGE,
            workspace_root=container_root,
            docker_workspace_root=host_root,
        ),
    ).run(target(), external_run_id="worker-20260719-001")

    assert report.status is ReviewEvidenceStatus.PASSED
    docker = next(call[0] for call in executor.calls if call[0][:2] == ["docker", "run"])
    workspace_mount = next(argument for argument in docker if argument.startswith("--mount="))
    assert workspace_mount.startswith(
        f"--mount=type=bind,src={host_root}/neko-plugin-review-"
    )
    assert workspace_mount.endswith("/workspace,dst=/workspace,readonly")
    assert str(container_root) not in workspace_mount


def test_runner_rejects_relative_worker_workspace_roots():
    executor = FakeExecutor(ruff_result=CommandResult(0, "[]", ""))

    with pytest.raises(ValueError, match="workspace root must be absolute"):
        runner(
            executor,
            config=ReviewRunnerConfig(
                ruff_image=RUFF_IMAGE,
                workspace_root=Path("relative/workspaces"),
                docker_workspace_root=Path("/srv/neko-market-review-workspaces"),
            ),
        )


def test_runner_refuses_a_checkout_that_does_not_match_the_snapshot_commit():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        checked_out_commit="b" * 40,
    )

    with pytest.raises(RunnerError, match="checked out commit"):
        runner(executor).run(target(), external_run_id="manual-20260719-003")

    assert all(call[0][0] != "docker" for call in executor.calls)


@pytest.mark.parametrize(
    "repo_url",
    [
        "https://github.com.evil.example/Project-N-E-K-O/n.e.k.o_plugin_demo",
        "ssh://git@github.com/Project-N-E-K-O/n.e.k.o_plugin_demo",
        "https://github.com/Project-N-E-K-O/not-a-plugin",
    ],
)
def test_runner_only_accepts_canonical_github_plugin_repositories(repo_url: str):
    executor = FakeExecutor(ruff_result=CommandResult(0, "[]", ""))

    with pytest.raises(RunnerError, match="repository"):
        runner(executor).run(target(repo_url), external_run_id="manual-20260719-004")

    assert executor.calls == []


def test_runner_turns_a_ruff_tool_failure_into_visible_error_evidence():
    executor = FakeExecutor(
        ruff_result=CommandResult(2, "", "ruff failed to parse configuration\nsecret=hidden")
    )

    report = runner(executor).run(target(), external_run_id="manual-20260719-005")

    assert report.status is ReviewEvidenceStatus.ERROR
    assert len(report.findings) == 1
    assert report.findings[0].rule_id == "runner-error"
    assert report.findings[0].severity is ReviewCommentSeverity.MAJOR
    assert report.findings[0].message == "Ruff exited with status 2; inspect trusted runner logs"
    assert "secret" not in report.findings[0].message


def test_runner_requires_a_digest_pinned_official_ruff_image():
    executor = FakeExecutor(ruff_result=CommandResult(0, "[]", ""))

    with pytest.raises(ValueError, match="audited digest-pinned"):
        DeterministicReviewRunner(
            executor=executor,
            repository_inspector=FakeRepositoryInspector(),
            config=ReviewRunnerConfig(ruff_image="ghcr.io/astral-sh/ruff:latest"),
        )


def test_runner_rejects_an_oversized_tree_before_git_checkout():
    executor = FakeExecutor(ruff_result=CommandResult(0, "[]", ""))
    inspector = FakeRepositoryInspector(RunnerError("repository exceeds budget"))

    with pytest.raises(RunnerError, match="exceeds budget"):
        runner(executor, inspector).run(target(), external_run_id="manual-20260719-006")

    assert executor.calls == []


def test_github_inspector_checks_the_exact_commit_and_rejects_oversized_blobs():
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if "/commits/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "sha": COMMIT,
                    "commit": {"tree": {"sha": "d" * 40}},
                },
            )
        return httpx.Response(
            200,
            json={
                "truncated": False,
                "tree": [{"type": "blob", "path": "large.py", "size": 51}],
            },
        )

    inspector = GitHubRepositoryInspector(transport=httpx.MockTransport(handler))

    with pytest.raises(RunnerError, match="size limit"):
        inspector(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            max_files=10,
            max_bytes=50,
            max_metadata_bytes=10_000,
            timeout_seconds=1,
        )

    assert requests == [
        f"https://api.github.com/repos/Project-N-E-K-O/n.e.k.o_plugin_demo/commits/{COMMIT}",
        f"https://api.github.com/repos/Project-N-E-K-O/n.e.k.o_plugin_demo/git/trees/{'d' * 40}?recursive=1",
    ]


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_github_inspector_marks_rate_limits_and_server_failures_transient(
    status_code: int,
):
    inspector = GitHubRepositoryInspector(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(status_code, json={"message": "retry"})
        )
    )

    with pytest.raises(TransientRunnerError, match="temporarily unavailable"):
        inspector(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            max_files=10,
            max_bytes=50,
            max_metadata_bytes=10_000,
            timeout_seconds=1,
        )


def test_github_inspector_keeps_client_rejection_permanent():
    inspector = GitHubRepositoryInspector(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(404, json={"message": "missing"})
        )
    )

    with pytest.raises(RunnerError, match="request was rejected") as captured:
        inspector(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            max_files=10,
            max_bytes=50,
            max_metadata_bytes=10_000,
            timeout_seconds=1,
        )

    assert not isinstance(captured.value, TransientRunnerError)


def test_github_inspector_marks_transport_timeout_transient():
    def timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("temporary timeout")

    inspector = GitHubRepositoryInspector(transport=httpx.MockTransport(timeout))

    with pytest.raises(TransientRunnerError, match="temporarily unavailable"):
        inspector(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_demo",
            commit_sha=COMMIT,
            max_files=10,
            max_bytes=50,
            max_metadata_bytes=10_000,
            timeout_seconds=1,
        )


def test_command_executor_keeps_resource_boundary_timeout_permanent():
    with pytest.raises(RunnerError, match="timed out") as captured:
        run_command(
            [sys.executable, "-c", "import time; time.sleep(2)"],
            cwd=None,
            timeout_seconds=1,
            max_stdout_bytes=100,
            max_stderr_bytes=100,
        )
    assert isinstance(captured.value, CommandTimeoutError)
    assert not isinstance(captured.value, TransientRunnerError)


def test_runner_marks_git_fetch_timeout_transient_after_the_commit_was_verified():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        checkout_error=CommandTimeoutError("trusted command timed out after 90 seconds"),
    )

    with pytest.raises(TransientRunnerError, match="checkout timed out"):
        runner(executor).run(target(), external_run_id="manual-checkout-timeout")

    assert all(call[0][:2] != ["docker", "run"] for call in executor.calls)


def test_command_executor_stops_reading_when_stdout_exceeds_the_hard_limit():
    with pytest.raises(RunnerError, match="output limit") as captured:
        run_command(
            [sys.executable, "-c", "print('x' * 10000)"],
            cwd=None,
            timeout_seconds=5,
            max_stdout_bytes=100,
            max_stderr_bytes=100,
        )
    assert not isinstance(captured.value, TransientRunnerError)


def test_runner_keeps_ambiguous_checkout_command_failure_permanent():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        checkout_result=CommandResult(128, "", "temporary upstream failure"),
    )

    with pytest.raises(RunnerError, match="checkout") as captured:
        runner(executor).run(target(), external_run_id="manual-checkout-retry")
    assert not isinstance(captured.value, TransientRunnerError)


def test_runner_records_a_safe_error_and_removes_the_container_after_output_overflow():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        ruff_error=RunnerError("untrusted output overflow"),
    )

    report = runner(executor).run(target(), external_run_id="manual-20260719-007")

    assert report.status is ReviewEvidenceStatus.ERROR
    assert report.retryable is False
    assert report.findings[0].message == "Ruff exceeded the trusted execution boundary"
    cleanup = next(call[0] for call in executor.calls if call[0][:3] == ["docker", "rm", "--force"])
    assert cleanup[-1].startswith("neko-plugin-review-")


def test_runner_keeps_ruff_command_timeout_permanent():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        ruff_error=CommandTimeoutError("trusted command timed out after 120 seconds"),
    )

    report = runner(executor).run(target(), external_run_id="manual-ruff-timeout")

    assert report.status is ReviewEvidenceStatus.ERROR
    assert report.retryable is False


def test_runner_marks_transient_ruff_execution_error_evidence_retryable():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        ruff_error=TransientRunnerError("docker timed out"),
    )

    report = runner(executor).run(target(), external_run_id="manual-ruff-retry")

    assert report.status is ReviewEvidenceStatus.ERROR
    assert report.retryable is True


def test_runner_records_error_evidence_when_the_container_cannot_be_removed():
    executor = FakeExecutor(
        ruff_result=CommandResult(0, "[]", ""),
        ruff_error=TransientRunnerError("docker timed out"),
        cleanup_result=CommandResult(1, "", "daemon refused cleanup"),
    )

    report = runner(executor).run(target(), external_run_id="manual-20260719-008")

    assert report.status is ReviewEvidenceStatus.ERROR
    assert report.retryable is False
    assert report.findings[0].message == (
        "Ruff exceeded the trusted execution boundary and its isolated container "
        "could not be removed"
    )
