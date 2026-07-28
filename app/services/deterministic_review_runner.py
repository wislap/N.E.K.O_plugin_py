from __future__ import annotations

import hashlib
import json
import os
import re
import selectors
import subprocess
import time
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Callable, Protocol
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.services.review_evidence_service import (
    FULL_GIT_COMMIT,
    ReviewEvidenceFindingInput,
    ReviewEvidenceReport,
)


PLUGIN_REPOSITORY = re.compile(r"^n\.e\.k\.o_plugin_[a-z0-9_]+$", re.IGNORECASE)
PINNED_RUFF_IMAGE = re.compile(
    r"^ghcr\.io/astral-sh/ruff@sha256:[0-9a-f]{64}$"
)
DEFAULT_RUFF_IMAGE = (
    "ghcr.io/astral-sh/ruff@"
    "sha256:d45e9732163e5397a2140f104ec4e67d822a151114927183bf44a9b7a0bb5f12"
)
DEFAULT_RUFF_POLICY = Path(__file__).resolve().parents[2] / "config" / "review" / "ruff.toml"
RUFF_POLICY_SHA256 = "468beb8c0dbaaf6c981d8fbef26bb22584ac2363376e3128cd8160610de6de73"
REVIEW_CONFIG_VERSION = (
    "ruff-0.12.4-bundle-sha256:"
    "88be4bc0498dfbf58700bbc8c83cc428e52b7f53a6b15d85d94353d37cdca995"
)


class RunnerError(RuntimeError):
    pass


class CommandTimeoutError(RunnerError):
    """A trusted command exceeded its wall-clock execution limit."""


class TransientRunnerError(RunnerError):
    """A trusted infrastructure failure that may succeed on a finite retry."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class CommandExecutor(Protocol):
    def __call__(
        self,
        args: list[str],
        *,
        cwd: Path | None,
        timeout_seconds: int,
        max_stdout_bytes: int,
        max_stderr_bytes: int,
    ) -> CommandResult: ...


class RepositoryInspector(Protocol):
    def __call__(
        self,
        *,
        owner: str,
        repository: str,
        commit_sha: str,
        max_files: int,
        max_bytes: int,
        max_metadata_bytes: int,
        timeout_seconds: int,
    ) -> None: ...


@dataclass(frozen=True)
class ReviewTarget:
    submission_id: int
    snapshot_id: int
    repo_url: str
    commit_sha: str


@dataclass(frozen=True)
class ReviewRunnerConfig:
    ruff_image: str = DEFAULT_RUFF_IMAGE
    ruff_policy_path: Path = DEFAULT_RUFF_POLICY
    config_version: str = REVIEW_CONFIG_VERSION
    checkout_timeout_seconds: int = 90
    metadata_timeout_seconds: int = 15
    ruff_timeout_seconds: int = 120
    max_files: int = 5_000
    max_checkout_bytes: int = 50 * 1024 * 1024
    max_metadata_bytes: int = 2 * 1024 * 1024
    max_report_bytes: int = 5 * 1024 * 1024
    max_stderr_bytes: int = 64 * 1024
    max_findings: int = 500
    workspace_root: Path | None = None
    docker_workspace_root: Path | None = None


class GitHubRepositoryInspector:
    """Reject oversized GitHub trees before git materializes untrusted files."""

    def __init__(
        self,
        *,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.token = token
        self.transport = transport

    def __call__(
        self,
        *,
        owner: str,
        repository: str,
        commit_sha: str,
        max_files: int,
        max_bytes: int,
        max_metadata_bytes: int,
        timeout_seconds: int,
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "neko-market-review-runner",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            with httpx.Client(
                base_url="https://api.github.com",
                headers=headers,
                timeout=timeout_seconds,
                transport=self.transport,
            ) as client:
                commit = self._bounded_json(
                    client,
                    f"/repos/{owner}/{repository}/commits/{commit_sha}",
                    max_metadata_bytes,
                )
                if not isinstance(commit, dict) or str(commit.get("sha", "")).lower() != commit_sha:
                    raise RunnerError("GitHub did not resolve the requested immutable commit")
                tree_sha = (
                    commit.get("commit", {}).get("tree", {}).get("sha")
                    if isinstance(commit.get("commit"), dict)
                    else None
                )
                if not isinstance(tree_sha, str) or not FULL_GIT_COMMIT.fullmatch(tree_sha.lower()):
                    raise RunnerError("GitHub commit metadata did not contain a full tree id")
                tree = self._bounded_json(
                    client,
                    f"/repos/{owner}/{repository}/git/trees/{tree_sha}?recursive=1",
                    max_metadata_bytes,
                )
        except httpx.HTTPError as error:
            raise TransientRunnerError(
                "GitHub repository metadata is temporarily unavailable"
            ) from error

        if not isinstance(tree, dict) or tree.get("truncated") is not False:
            raise RunnerError("GitHub repository tree is incomplete or invalid")
        entries = tree.get("tree")
        if not isinstance(entries, list) or len(entries) > max_files * 2:
            raise RunnerError("GitHub repository tree exceeds the review entry limit")
        file_count = 0
        total_bytes = 0
        for entry in entries:
            if not isinstance(entry, dict):
                raise RunnerError("GitHub repository tree contains invalid entries")
            entry_type = entry.get("type")
            if entry_type == "tree":
                continue
            if entry_type != "blob":
                raise RunnerError("GitHub repository tree contains unsupported entries")
            size = entry.get("size")
            if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                raise RunnerError("GitHub repository blob size is invalid")
            file_count += 1
            total_bytes += size
            if file_count > max_files:
                raise RunnerError("plugin repository contains too many files")
            if total_bytes > max_bytes:
                raise RunnerError("plugin repository exceeds the review size limit")

    @staticmethod
    def _bounded_json(client: httpx.Client, path: str, limit: int) -> object:
        payload = bytearray()
        with client.stream("GET", path) as response:
            if response.status_code != 200:
                if response.status_code == 429 or response.status_code >= 500:
                    raise TransientRunnerError(
                        "GitHub repository metadata is temporarily unavailable"
                    )
                raise RunnerError("GitHub repository metadata request was rejected")
            content_length = response.headers.get("content-length")
            if content_length is not None:
                try:
                    declared_length = int(content_length)
                except ValueError as error:
                    raise RunnerError("GitHub repository metadata length is invalid") from error
                if declared_length > limit:
                    raise RunnerError("GitHub repository metadata exceeds the response limit")
            for chunk in response.iter_bytes():
                if len(payload) + len(chunk) > limit:
                    raise RunnerError("GitHub repository metadata exceeds the response limit")
                payload.extend(chunk)
        try:
            return json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RunnerError("GitHub repository metadata is invalid") from error


def run_command(
    args: list[str],
    *,
    cwd: Path | None,
    timeout_seconds: int,
    max_stdout_bytes: int,
    max_stderr_bytes: int,
) -> CommandResult:
    try:
        process = subprocess.Popen(
            args,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_LFS_SKIP_SMUDGE": "1",
            },
        )
    except OSError as error:
        raise RunnerError(f"could not start trusted runner command: {args[0]}") from error
    assert process.stdout is not None
    assert process.stderr is not None
    streams = selectors.DefaultSelector()
    streams.register(process.stdout, selectors.EVENT_READ, ("stdout", max_stdout_bytes))
    streams.register(process.stderr, selectors.EVENT_READ, ("stderr", max_stderr_bytes))
    output = {"stdout": bytearray(), "stderr": bytearray()}
    deadline = time.monotonic() + timeout_seconds
    try:
        while streams.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CommandTimeoutError(
                    f"trusted command timed out after {timeout_seconds} seconds"
                )
            for key, _ in streams.select(timeout=min(remaining, 0.25)):
                channel, limit = key.data
                chunk = os.read(key.fileobj.fileno(), 64 * 1024)
                if not chunk:
                    streams.unregister(key.fileobj)
                    continue
                if len(output[channel]) + len(chunk) > limit:
                    raise RunnerError(
                        f"trusted command {channel} exceeded the output limit"
                    )
                output[channel].extend(chunk)
        returncode = process.wait(timeout=max(1, int(deadline - time.monotonic())))
    except RunnerError:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        raise
    except subprocess.TimeoutExpired:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        raise CommandTimeoutError(
            f"trusted command timed out after {timeout_seconds} seconds"
        ) from None
    finally:
        streams.close()
        process.stdout.close()
        process.stderr.close()
    return CommandResult(
        returncode,
        output["stdout"].decode("utf-8", errors="replace"),
        output["stderr"].decode("utf-8", errors="replace"),
    )


class DeterministicReviewRunner:
    """Check one immutable plugin snapshot without executing plugin code."""

    def __init__(
        self,
        *,
        executor: CommandExecutor = run_command,
        repository_inspector: RepositoryInspector | None = None,
        config: ReviewRunnerConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.executor = executor
        self.repository_inspector = repository_inspector or GitHubRepositoryInspector(
            token=os.environ.get("GITHUB_TOKEN"),
        )
        self.config = config or ReviewRunnerConfig()
        self.clock = clock or (lambda: datetime.now(UTC))
        if self.config.workspace_root is not None:
            if not self.config.workspace_root.is_absolute():
                raise ValueError("review workspace root must be absolute")
            if (
                not self.config.workspace_root.is_dir()
                or self.config.workspace_root.is_symlink()
            ):
                raise ValueError("review workspace root must be a real directory")
        if self.config.docker_workspace_root is not None:
            if self.config.workspace_root is None:
                raise ValueError(
                    "Docker workspace root requires a review workspace root"
                )
            if not self.config.docker_workspace_root.is_absolute():
                raise ValueError("Docker workspace root must be absolute")
        if (
            not PINNED_RUFF_IMAGE.fullmatch(self.config.ruff_image)
            or self.config.ruff_image != DEFAULT_RUFF_IMAGE
        ):
            raise ValueError("Ruff image must match the audited digest-pinned image")
        try:
            policy_bytes = self.config.ruff_policy_path.read_bytes()
            policy_digest = hashlib.sha256(policy_bytes).hexdigest()
            policy = tomllib.loads(policy_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise ValueError("trusted Ruff policy could not be read") from error
        if policy_digest != RUFF_POLICY_SHA256:
            raise ValueError("trusted Ruff policy digest does not match its config version")
        bundle_digest = hashlib.sha256(
            f"{self.config.ruff_image}|{policy_digest}".encode("utf-8")
        ).hexdigest()
        if self.config.config_version != f"ruff-0.12.4-bundle-sha256:{bundle_digest}":
            raise ValueError("review config version does not match the image and policy bundle")
        self.ruff_policy_args = self._policy_arguments(policy)

    def run(
        self,
        target: ReviewTarget,
        *,
        external_run_id: str,
    ) -> ReviewEvidenceReport:
        repository_url, owner, repository = self._canonical_repository(target.repo_url)
        commit_sha = target.commit_sha.lower()
        if not FULL_GIT_COMMIT.fullmatch(commit_sha):
            raise RunnerError("review target must contain a full immutable commit")
        if not external_run_id.strip():
            raise RunnerError("external run id is required")
        self.repository_inspector(
            owner=owner,
            repository=repository,
            commit_sha=commit_sha,
            max_files=self.config.max_files,
            max_bytes=self.config.max_checkout_bytes,
            max_metadata_bytes=self.config.max_metadata_bytes,
            timeout_seconds=self.config.metadata_timeout_seconds,
        )

        with TemporaryDirectory(
            prefix="neko-plugin-review-",
            dir=self.config.workspace_root,
        ) as temporary:
            workspace = Path(temporary) / "workspace"
            self._checkout(repository_url, commit_sha, workspace)
            self._validate_workspace_budget(workspace)
            container_name = f"neko-plugin-review-{uuid4().hex}"
            try:
                result = self.executor(
                    self._ruff_command(workspace, container_name),
                    cwd=None,
                    timeout_seconds=self.config.ruff_timeout_seconds,
                    max_stdout_bytes=self.config.max_report_bytes,
                    max_stderr_bytes=self.config.max_stderr_bytes,
                )
            except RunnerError as execution_error:
                retryable = isinstance(execution_error, TransientRunnerError)
                try:
                    self._remove_container(container_name)
                    message = "Ruff exceeded the trusted execution boundary"
                except RunnerError:
                    retryable = False
                    message = (
                        "Ruff exceeded the trusted execution boundary and its "
                        "isolated container could not be removed"
                    )
                return self._error_report(
                    external_run_id=external_run_id.strip(),
                    commit_sha=commit_sha,
                    completed_at=self._completed_at(),
                    message=message,
                    retryable=retryable,
                )

        return self._build_report(
            result,
            external_run_id=external_run_id.strip(),
            commit_sha=commit_sha,
            completed_at=self._completed_at(),
        )

    def _completed_at(self) -> datetime:
        completed_at = self.clock()
        if completed_at.tzinfo is None:
            raise RunnerError("runner clock must return a timezone-aware timestamp")
        return completed_at.astimezone(UTC)

    def _remove_container(self, container_name: str) -> None:
        try:
            result = self.executor(
                ["docker", "rm", "--force", container_name],
                cwd=None,
                timeout_seconds=15,
                max_stdout_bytes=self.config.max_stderr_bytes,
                max_stderr_bytes=self.config.max_stderr_bytes,
            )
        except RunnerError as error:
            raise RunnerError(
                "could not remove isolated review container"
            ) from error
        if result.returncode != 0:
            raise RunnerError("could not remove isolated review container")

    def _checkout(self, repository_url: str, commit_sha: str, workspace: Path) -> None:
        workspace.mkdir(parents=True)
        commands = (
            ["git", "init", "--quiet", "."],
            ["git", "remote", "add", "origin", repository_url],
            [
                "git",
                "-c",
                "protocol.file.allow=never",
                "-c",
                "submodule.recurse=false",
                "fetch",
                "--quiet",
                "--depth=1",
                "--no-tags",
                "origin",
                commit_sha,
            ],
            [
                "git",
                "-c",
                "advice.detachedHead=false",
                "checkout",
                "--quiet",
                "--detach",
                "FETCH_HEAD",
            ],
        )
        for command in commands:
            try:
                result = self.executor(
                    command,
                    cwd=workspace,
                    timeout_seconds=self.config.checkout_timeout_seconds,
                    max_stdout_bytes=self.config.max_stderr_bytes,
                    max_stderr_bytes=self.config.max_stderr_bytes,
                )
            except CommandTimeoutError as error:
                if "fetch" in command:
                    raise TransientRunnerError(
                        "GitHub checkout timed out temporarily"
                    ) from error
                raise
            if result.returncode != 0:
                raise RunnerError("could not checkout the immutable plugin commit")

        resolved = self.executor(
            ["git", "rev-parse", "HEAD"],
            cwd=workspace,
            timeout_seconds=self.config.checkout_timeout_seconds,
            max_stdout_bytes=self.config.max_stderr_bytes,
            max_stderr_bytes=self.config.max_stderr_bytes,
        )
        if resolved.returncode != 0 or resolved.stdout.strip().lower() != commit_sha:
            raise RunnerError("checked out commit does not match the submission snapshot")

    def _validate_workspace_budget(self, workspace: Path) -> None:
        file_count = 0
        total_bytes = 0
        for path in workspace.rglob("*"):
            if ".git" in path.relative_to(workspace).parts:
                continue
            if path.is_symlink():
                raise RunnerError("plugin repository contains unsupported symbolic links")
            if not path.is_file():
                continue
            file_count += 1
            total_bytes += path.stat().st_size
            if file_count > self.config.max_files:
                raise RunnerError("plugin repository contains too many files")
            if total_bytes > self.config.max_checkout_bytes:
                raise RunnerError("plugin repository exceeds the review size limit")

    def _ruff_command(self, workspace: Path, container_name: str) -> list[str]:
        docker_workspace = workspace
        if self.config.workspace_root is not None:
            relative_workspace = workspace.relative_to(self.config.workspace_root)
            docker_workspace = (
                self.config.docker_workspace_root or self.config.workspace_root
            ) / relative_workspace
        return [
            "docker",
            "run",
            "--rm",
            f"--name={container_name}",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--pids-limit=64",
            "--memory=512m",
            "--cpus=1",
            "--user=65534:65534",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m",
            f"--mount=type=bind,src={docker_workspace},dst=/workspace,readonly",
            "--workdir=/workspace",
            self.config.ruff_image,
            "check",
            "--isolated",
            *self.ruff_policy_args,
            "--output-format=json",
            "--no-cache",
            ".",
        ]

    @staticmethod
    def _policy_arguments(policy: object) -> tuple[str, ...]:
        if not isinstance(policy, dict) or set(policy) != {
            "target-version",
            "line-length",
            "exclude",
            "respect-gitignore",
            "lint",
        }:
            raise ValueError("trusted Ruff policy has unsupported keys")
        lint = policy["lint"]
        target_version = policy["target-version"]
        line_length = policy["line-length"]
        excluded = policy["exclude"]
        respect_gitignore = policy["respect-gitignore"]
        if not isinstance(lint, dict) or set(lint) != {"select", "ignore-noqa"}:
            raise ValueError("trusted Ruff lint policy has unsupported keys")
        selected = lint["select"]
        ignore_noqa = lint["ignore-noqa"]
        if (
            not isinstance(target_version, str)
            or not re.fullmatch(r"py\d{2,3}", target_version)
            or not isinstance(line_length, int)
            or isinstance(line_length, bool)
            or not 80 <= line_length <= 200
            or not isinstance(selected, list)
            or not selected
            or any(
                not isinstance(rule, str) or not re.fullmatch(r"[A-Z][A-Z0-9]*", rule)
                for rule in selected
            )
            or not isinstance(excluded, list)
            or not excluded
            or any(not isinstance(pattern, str) or not pattern for pattern in excluded)
            or respect_gitignore is not False
            or ignore_noqa is not True
        ):
            raise ValueError("trusted Ruff policy values are invalid")
        return (
            f"--target-version={target_version}",
            f"--line-length={line_length}",
            f"--select={','.join(selected)}",
            f"--exclude={','.join(excluded)}",
            "--no-respect-gitignore",
            "--ignore-noqa",
        )

    def _build_report(
        self,
        result: CommandResult,
        *,
        external_run_id: str,
        commit_sha: str,
        completed_at: datetime,
    ) -> ReviewEvidenceReport:
        if result.returncode not in {0, 1}:
            return self._error_report(
                external_run_id=external_run_id,
                commit_sha=commit_sha,
                completed_at=completed_at,
                message=f"Ruff exited with status {result.returncode}; inspect trusted runner logs",
            )
        if len(result.stdout.encode("utf-8")) > self.config.max_report_bytes:
            return self._error_report(
                external_run_id=external_run_id,
                commit_sha=commit_sha,
                completed_at=completed_at,
                message="Ruff report exceeded the trusted import size limit",
            )
        try:
            payload = json.loads(result.stdout)
            if not isinstance(payload, list) or len(payload) > self.config.max_findings:
                raise ValueError("Ruff finding collection is invalid")
            findings = tuple(self._parse_finding(item) for item in payload)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return self._error_report(
                external_run_id=external_run_id,
                commit_sha=commit_sha,
                completed_at=completed_at,
                message="Ruff returned an invalid report; inspect trusted runner logs",
            )
        if result.returncode == 1 and not findings:
            return self._error_report(
                external_run_id=external_run_id,
                commit_sha=commit_sha,
                completed_at=completed_at,
                message="Ruff returned an inconsistent report; inspect trusted runner logs",
            )
        return ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff-runner",
            external_run_id=external_run_id,
            commit_sha=commit_sha,
            status=(ReviewEvidenceStatus.FAILED if findings else ReviewEvidenceStatus.PASSED),
            config_version=self.config.config_version,
            completed_at=completed_at,
            findings=findings,
        )

    def _parse_finding(self, item: object) -> ReviewEvidenceFindingInput:
        if not isinstance(item, dict):
            raise ValueError("finding must be an object")
        code = item["code"]
        message = item["message"]
        location = item["location"]
        end_location = item["end_location"]
        if not isinstance(code, str) or not isinstance(message, str):
            raise ValueError("finding text fields are invalid")
        if not code or len(code) > 160 or not message or len(message) > 8_000:
            raise ValueError("finding text fields exceed the evidence contract")
        if not isinstance(location, dict) or not isinstance(end_location, dict):
            raise ValueError("finding locations are invalid")
        start_line = location["row"]
        end_line = end_location["row"]
        if not isinstance(start_line, int) or not isinstance(end_line, int):
            raise ValueError("finding line numbers are invalid")
        if start_line < 1 or end_line < start_line:
            raise ValueError("finding line numbers are outside the source range")
        target_path = self._normalize_target_path(item["filename"])
        fingerprint_payload = json.dumps(
            {
                "message": message,
                "path": target_path,
                "rule": code,
                "start_line": start_line,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return ReviewEvidenceFindingInput(
            tool="ruff",
            rule_id=code,
            severity=ReviewCommentSeverity.MINOR,
            target_path=target_path,
            start_line=start_line,
            end_line=end_line,
            message=message,
            fingerprint=hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest(),
        )

    @staticmethod
    def _normalize_target_path(filename: object) -> str:
        if not isinstance(filename, str):
            raise ValueError("finding filename is invalid")
        normalized = filename.replace("\\", "/")
        if normalized.startswith("/workspace/"):
            normalized = normalized.removeprefix("/workspace/")
        path = PurePosixPath(normalized)
        if path.is_absolute() or not normalized or ".." in path.parts or len(path.as_posix()) > 500:
            raise ValueError("finding path escapes the review workspace")
        return path.as_posix()

    def _error_report(
        self,
        *,
        external_run_id: str,
        commit_sha: str,
        completed_at: datetime,
        message: str,
        retryable: bool = False,
    ) -> ReviewEvidenceReport:
        return ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff-runner",
            external_run_id=external_run_id,
            commit_sha=commit_sha,
            status=ReviewEvidenceStatus.ERROR,
            config_version=self.config.config_version,
            completed_at=completed_at,
            findings=(
                ReviewEvidenceFindingInput(
                    tool="ruff",
                    rule_id="runner-error",
                    severity=ReviewCommentSeverity.MAJOR,
                    message=message,
                ),
            ),
            retryable=retryable,
        )

    @staticmethod
    def _canonical_repository(repo_url: str) -> tuple[str, str, str]:
        parsed = urlparse(repo_url)
        if (
            parsed.scheme != "https"
            or parsed.netloc.lower() != "github.com"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise RunnerError("repository must be a canonical HTTPS GitHub URL")
        parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(parts) != 2:
            raise RunnerError("repository must identify one GitHub repository")
        owner, repository = parts
        repository = repository.removesuffix(".git")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not PLUGIN_REPOSITORY.fullmatch(repository):
            raise RunnerError("repository does not match the plugin naming contract")
        return f"https://github.com/{owner}/{repository}.git", owner, repository
