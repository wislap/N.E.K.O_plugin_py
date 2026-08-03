from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.services.review_evidence_service import ReviewEvidenceReport


class RunnerError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        diagnostic_code: str | None = None,
        details_url: str | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        super().__init__(message)
        self.diagnostic_code = diagnostic_code
        self.details_url = details_url
        self.retry_at = retry_at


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
