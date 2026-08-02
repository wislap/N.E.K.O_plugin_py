from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.services.review_evidence_service import ReviewEvidenceReport


class RunnerError(RuntimeError):
    pass


class TransientRunnerError(RunnerError):
    """An infrastructure condition that may succeed on a finite retry."""


@dataclass(frozen=True)
class ReviewTarget:
    submission_id: int
    snapshot_id: int
    repo_url: str
    commit_sha: str
    plugin_id: str | None = None


class CompletedReportRunner(Protocol):
    def run(
        self,
        target: ReviewTarget,
        *,
        external_run_id: str,
    ) -> ReviewEvidenceReport: ...
