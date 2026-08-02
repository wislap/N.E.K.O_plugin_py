from __future__ import annotations

import enum
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.core.git import FULL_GIT_COMMIT
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.services.review_evidence_service import ReviewEvidenceReport
from app.services.review_runner import ReviewTarget, RunnerError, TransientRunnerError


class PluginVerificationState(str, enum.Enum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"


class PluginVerificationContractError(ValueError):
    pass


@dataclass(frozen=True)
class PluginVerificationTarget:
    repository_url: str
    commit_sha: str
    plugin_id: str


@dataclass(frozen=True)
class PluginVerificationResult:
    state: PluginVerificationState
    commit_sha: str
    run_id: int | None = None
    details_url: str | None = None
    verifier_revision: str | None = None
    completed_at: datetime | None = None
    failure_reason: str | None = None
    retryable: bool = False


class GitHubPluginVerificationProvider:
    """Resolve standard GitHub Actions verification for one immutable commit."""

    workflow_path = ".github/workflows/verify.yml"
    verifier_workflow = (
        "Project-N-E-K-O/N.E.K.O/.github/workflows/plugin-market-verify.yml@"
    )
    max_evidence_archive_bytes = 128 * 1024

    def __init__(
        self,
        *,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.token = token if token is not None else settings.GITHUB_TOKEN
        self.transport = transport

    def verify(self, target: PluginVerificationTarget) -> PluginVerificationResult:
        owner, repository = self._parse_repository(target.repository_url)
        commit_sha = target.commit_sha.strip().lower()
        if not FULL_GIT_COMMIT.fullmatch(commit_sha):
            raise ValueError("plugin verification requires a full immutable commit")

        try:
            with httpx.Client(
                base_url="https://api.github.com",
                headers=self._headers(),
                timeout=10.0,
                transport=self.transport,
                follow_redirects=True,
            ) as client:
                response = client.get(
                    f"/repos/{owner}/{repository}/actions/runs",
                    params={"head_sha": commit_sha, "per_page": 100},
                )
                response.raise_for_status()
                runs = response.json().get("workflow_runs", [])
                return self._resolve_runs(
                    client=client,
                    owner=owner,
                    repository=repository,
                    commit_sha=commit_sha,
                    plugin_id=target.plugin_id,
                    runs=runs,
                )
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            return PluginVerificationResult(
                state=PluginVerificationState.ERROR,
                commit_sha=commit_sha,
                failure_reason=(
                    "GitHub Actions verification is temporarily unavailable"
                ),
                retryable=True,
            )

    def _resolve_runs(
        self,
        *,
        client: httpx.Client,
        owner: str,
        repository: str,
        commit_sha: str,
        plugin_id: str,
        runs: object,
    ) -> PluginVerificationResult:
        if not isinstance(runs, list):
            raise ValueError("GitHub returned invalid workflow runs")
        relevant_runs = [
            candidate
            for candidate in runs
            if str(candidate.get("path") or "").split("@", 1)[0]
            == self.workflow_path
            and candidate.get("head_sha", "").lower() == commit_sha
            and candidate.get("event") in {"push", "workflow_dispatch"}
        ]
        run = next(
            (
                candidate
                for candidate in relevant_runs
                if candidate.get("status") == "completed"
                and candidate.get("conclusion") == "success"
            ),
            None,
        )
        if run is None:
            failed_run = next(
                (
                    candidate
                    for candidate in relevant_runs
                    if candidate.get("status") == "completed"
                    and candidate.get("conclusion") not in {None, "success"}
                ),
                None,
            )
            if failed_run is not None:
                conclusion = str(failed_run.get("conclusion"))
                return PluginVerificationResult(
                    state=PluginVerificationState.FAILED,
                    commit_sha=commit_sha,
                    run_id=int(failed_run["id"]),
                    details_url=str(failed_run.get("html_url") or "") or None,
                    failure_reason=(
                        f"GitHub Actions verification concluded: {conclusion}"
                    ),
                    completed_at=self._completed_at(failed_run),
                )
            return PluginVerificationResult(
                state=PluginVerificationState.PENDING,
                commit_sha=commit_sha,
                retryable=True,
            )

        run_id = int(run["id"])
        run_response = client.get(
            f"/repos/{owner}/{repository}/actions/runs/{run_id}"
        )
        run_response.raise_for_status()
        referenced = run_response.json().get("referenced_workflows", [])

        verifier = next(
            (
                workflow
                for workflow in referenced
                if str(workflow.get("path", "")).startswith(self.verifier_workflow)
                and FULL_GIT_COMMIT.fullmatch(str(workflow.get("sha", "")).lower())
            ),
            None,
        )
        if verifier is None:
            return PluginVerificationResult(
                state=PluginVerificationState.FAILED,
                commit_sha=commit_sha,
                run_id=run_id,
                details_url=str(run.get("html_url") or "") or None,
                failure_reason="workflow did not call the standard N.E.K.O verifier",
                completed_at=self._completed_at(run),
            )
        try:
            evidence = self._load_evidence(
                client,
                owner=owner,
                repository=repository,
                run_id=run_id,
                plugin_id=plugin_id,
            )
        except PluginVerificationContractError as error:
            return PluginVerificationResult(
                state=PluginVerificationState.FAILED,
                commit_sha=commit_sha,
                run_id=run_id,
                details_url=str(run.get("html_url") or "") or None,
                completed_at=self._completed_at(run),
                failure_reason=str(error),
            )
        verifier_revision = str(verifier["sha"]).lower()
        if not self._matches_evidence(
            evidence,
            plugin_id=plugin_id,
            commit_sha=commit_sha,
            run_id=run_id,
            verifier_revision=verifier_revision,
        ):
            return PluginVerificationResult(
                state=PluginVerificationState.FAILED,
                commit_sha=commit_sha,
                run_id=run_id,
                details_url=str(run.get("html_url") or "") or None,
                completed_at=self._completed_at(run),
                failure_reason="GitHub Actions verification evidence is invalid",
            )
        return PluginVerificationResult(
            state=PluginVerificationState.PASSED,
            commit_sha=commit_sha,
            run_id=run_id,
            details_url=str(run.get("html_url") or "") or None,
            verifier_revision=verifier_revision,
            completed_at=self._completed_at(run),
        )

    def _load_evidence(
        self,
        client: httpx.Client,
        *,
        owner: str,
        repository: str,
        run_id: int,
        plugin_id: str,
    ) -> dict[str, object]:
        response = client.get(
            f"/repos/{owner}/{repository}/actions/runs/{run_id}/artifacts"
        )
        response.raise_for_status()
        artifacts = response.json().get("artifacts", [])
        artifact = next(
            (
                item
                for item in artifacts
                if item.get("name") == f"{plugin_id}-market-evidence"
                and item.get("expired") is False
            ),
            None,
        )
        if artifact is None:
            raise PluginVerificationContractError(
                "standard verification evidence artifact is missing"
            )
        archive = bytearray()
        with client.stream("GET", str(artifact["archive_download_url"])) as download:
            download.raise_for_status()
            for chunk in download.iter_bytes():
                if len(archive) + len(chunk) > self.max_evidence_archive_bytes:
                    raise PluginVerificationContractError(
                        "verification evidence artifact is too large"
                    )
                archive.extend(chunk)
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                if bundle.getinfo("market-evidence.json").file_size > 64 * 1024:
                    raise PluginVerificationContractError(
                        "verification evidence payload is too large"
                    )
                payload = json.loads(bundle.read("market-evidence.json"))
        except (KeyError, OSError, ValueError, zipfile.BadZipFile) as error:
            raise PluginVerificationContractError(
                "verification evidence artifact is invalid"
            ) from error
        if not isinstance(payload, dict):
            raise PluginVerificationContractError(
                "verification evidence artifact is invalid"
            )
        return payload

    @staticmethod
    def _matches_evidence(
        evidence: dict[str, object],
        *,
        plugin_id: str,
        commit_sha: str,
        run_id: int,
        verifier_revision: str,
    ) -> bool:
        return (
            evidence.get("schema_version") == 1
            and evidence.get("mode") == "verify"
            and evidence.get("plugin_id") == plugin_id
            and str(evidence.get("source_commit") or "").lower() == commit_sha
            and evidence.get("workflow_run_id") == run_id
            and evidence.get("neko_repository") == "Project-N-E-K-O/N.E.K.O"
            and str(evidence.get("neko_commit") or "").lower()
            == verifier_revision
        )

    @staticmethod
    def _completed_at(run: dict[str, object]) -> datetime:
        return datetime.fromisoformat(
            str(run["updated_at"]).replace("Z", "+00:00")
        ).astimezone(UTC)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "N.E.K.O-Plugin-Market",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    @staticmethod
    def _parse_repository(repository_url: str) -> tuple[str, str]:
        parsed = urlparse(repository_url)
        if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
            raise ValueError("plugin verification only supports GitHub HTTPS repositories")
        parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(parts) != 2:
            raise ValueError("plugin verification repository URL is invalid")
        return parts[0], parts[1].removesuffix(".git")


class GitHubActionReviewRunner:
    """Adapt GitHub workflow state into immutable Market review evidence."""

    def __init__(self, *, provider: GitHubPluginVerificationProvider | None = None):
        self.provider = provider or GitHubPluginVerificationProvider()

    def run(
        self,
        target: ReviewTarget,
        *,
        external_run_id: str,
    ) -> ReviewEvidenceReport:
        del external_run_id
        result = self.provider.verify(
            PluginVerificationTarget(
                repository_url=target.repo_url,
                commit_sha=target.commit_sha,
                plugin_id=target.plugin_id or target.repo_url.rstrip("/").split("/")[-1],
            )
        )
        if result.state in {PluginVerificationState.PENDING, PluginVerificationState.ERROR}:
            if result.retryable:
                raise TransientRunnerError(
                    result.failure_reason or "GitHub verification has not completed"
                )
            raise RunnerError(result.failure_reason or "GitHub verification failed")
        if result.run_id is None or result.completed_at is None:
            raise RunnerError("GitHub verification result is incomplete")
        if result.state is PluginVerificationState.PASSED:
            if result.verifier_revision is None:
                raise RunnerError("GitHub verifier revision is missing")
            status = ReviewEvidenceStatus.PASSED
            config_version = f"neko-verifier:{result.verifier_revision}"
        else:
            status = ReviewEvidenceStatus.FAILED
            config_version = "neko-verifier:github-actions"
        return ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="github-actions",
            external_run_id=str(result.run_id),
            commit_sha=result.commit_sha,
            status=status,
            config_version=config_version,
            completed_at=result.completed_at,
            details_url=result.details_url,
            check_id=PLUGIN_VERIFY_CHECK_ID,
        )
