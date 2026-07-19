from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.plugin_submission import PluginSubmissionSnapshot, ReviewCommentSeverity
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
)
FULL_GIT_COMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
MAX_FINDINGS_PER_REPORT = 500


@dataclass(frozen=True)
class ReviewEvidenceFindingInput:
    tool: str
    severity: ReviewCommentSeverity
    message: str
    rule_id: str | None = None
    target_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    fingerprint: str | None = None


@dataclass(frozen=True)
class ReviewEvidenceReport:
    source: ReviewEvidenceSource
    provider: str
    external_run_id: str
    commit_sha: str
    status: ReviewEvidenceStatus
    config_version: str
    completed_at: datetime
    findings: tuple[ReviewEvidenceFindingInput, ...] = ()
    details_url: str | None = None


class ReviewEvidenceService:
    """Persist immutable, commit-bound evidence behind one narrow interface."""

    load_options = (selectinload(ReviewEvidenceRun.findings),)

    async def record_completed_report(
        self,
        db: AsyncSession,
        *,
        snapshot: PluginSubmissionSnapshot,
        report: ReviewEvidenceReport,
    ) -> ReviewEvidenceRun:
        try:
            run = await self.stage_completed_report(
                db,
                snapshot=snapshot,
                report=report,
            )
            await db.commit()
            return run
        except IntegrityError:
            await db.rollback()
            canonical = self._canonicalize_report(report)
            report_digest = self._report_digest(canonical)
            replayed = await self._find_external_run(db, canonical)
            if (
                replayed is not None
                and replayed.snapshot_id == snapshot.id
                and replayed.report_digest == report_digest
            ):
                return replayed
            raise ValueError("external run id was already used for different evidence") from None

    async def stage_completed_report(
        self,
        db: AsyncSession,
        *,
        snapshot: PluginSubmissionSnapshot,
        report: ReviewEvidenceReport,
    ) -> ReviewEvidenceRun:
        """Validate and flush evidence without committing the caller's transaction."""
        canonical = self._canonicalize_report(report)
        self._validate_report(snapshot, canonical)
        report_digest = self._report_digest(canonical)
        existing = await self._find_external_run(db, canonical)
        if existing is not None:
            if existing.snapshot_id != snapshot.id or existing.report_digest != report_digest:
                raise ValueError("external run id was already used for different evidence")
            return existing

        run = ReviewEvidenceRun(
            snapshot_id=snapshot.id,
            source=canonical.source,
            provider=canonical.provider,
            external_run_id=canonical.external_run_id,
            commit_sha=canonical.commit_sha,
            status=canonical.status,
            config_version=canonical.config_version,
            report_digest=report_digest,
            details_url=canonical.details_url,
            completed_at=canonical.completed_at.replace(tzinfo=None),
            findings=[
                ReviewEvidenceFinding(
                    tool=finding.tool,
                    rule_id=finding.rule_id,
                    severity=finding.severity,
                    target_path=finding.target_path,
                    start_line=finding.start_line,
                    end_line=finding.end_line,
                    message=finding.message,
                    fingerprint=finding.fingerprint,
                )
                for finding in canonical.findings
            ],
        )
        db.add(run)
        await db.flush()
        return run

    async def list_for_snapshot(
        self,
        db: AsyncSession,
        snapshot_id: int,
    ) -> list[ReviewEvidenceRun]:
        result = await db.execute(
            select(ReviewEvidenceRun)
            .where(ReviewEvidenceRun.snapshot_id == snapshot_id)
            .options(*self.load_options)
            .order_by(ReviewEvidenceRun.completed_at.desc(), ReviewEvidenceRun.id.desc())
        )
        return list(result.scalars().all())

    async def get_submission_snapshot(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        snapshot_id: int,
    ) -> PluginSubmissionSnapshot | None:
        result = await db.execute(
            select(PluginSubmissionSnapshot).where(
                PluginSubmissionSnapshot.id == snapshot_id,
                PluginSubmissionSnapshot.submission_id == submission_id,
            )
        )
        return result.scalar_one_or_none()

    async def _find_external_run(
        self,
        db: AsyncSession,
        report: ReviewEvidenceReport,
    ) -> ReviewEvidenceRun | None:
        result = await db.execute(
            select(ReviewEvidenceRun)
            .where(
                ReviewEvidenceRun.source == report.source,
                ReviewEvidenceRun.provider == report.provider.strip(),
                ReviewEvidenceRun.external_run_id == report.external_run_id.strip(),
            )
            .options(*self.load_options)
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _validate_report(
        snapshot: PluginSubmissionSnapshot,
        report: ReviewEvidenceReport,
    ) -> None:
        snapshot_commit = (snapshot.resolved_commit or "").lower()
        report_commit = report.commit_sha
        if not FULL_GIT_COMMIT.fullmatch(snapshot_commit):
            raise ValueError("snapshot must have a full immutable commit before evidence can be recorded")
        if report_commit != snapshot_commit:
            raise ValueError("evidence commit does not match the submission snapshot commit")
        for label, value, limit in (
            ("provider", report.provider, 100),
            ("external_run_id", report.external_run_id, 255),
            ("config_version", report.config_version, 120),
        ):
            if not value or len(value) > limit:
                raise ValueError(f"evidence {label} is missing or too long")
        if report.details_url is not None and len(report.details_url) > 500:
            raise ValueError("evidence details_url is too long")
        if len(report.findings) > MAX_FINDINGS_PER_REPORT:
            raise ValueError("evidence report contains too many findings")
        for finding in report.findings:
            if not finding.tool or len(finding.tool) > 100:
                raise ValueError("evidence finding tool is missing or too long")
            if not finding.message or len(finding.message) > 8000:
                raise ValueError("evidence finding message is missing or too long")
            for label, value, limit in (
                ("rule_id", finding.rule_id, 160),
                ("target_path", finding.target_path, 500),
                ("fingerprint", finding.fingerprint, 255),
            ):
                if value is not None and len(value) > limit:
                    raise ValueError(f"evidence finding {label} is too long")
            if finding.start_line is not None and finding.start_line < 1:
                raise ValueError("evidence finding start_line must be positive")
            if finding.end_line is not None and finding.end_line < (finding.start_line or 1):
                raise ValueError("evidence finding end_line precedes start_line")

    @staticmethod
    def _report_digest(report: ReviewEvidenceReport) -> str:
        payload = {
            "source": report.source.value,
            "provider": report.provider,
            "external_run_id": report.external_run_id,
            "commit_sha": report.commit_sha,
            "status": report.status.value,
            "config_version": report.config_version,
            "details_url": report.details_url,
            "completed_at": report.completed_at.isoformat().replace("+00:00", "Z"),
            "findings": [
                {
                    "tool": finding.tool,
                    "rule_id": finding.rule_id,
                    "severity": finding.severity.value,
                    "target_path": finding.target_path,
                    "start_line": finding.start_line,
                    "end_line": finding.end_line,
                    "message": finding.message,
                    "fingerprint": finding.fingerprint,
                }
                for finding in report.findings
            ],
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @staticmethod
    def _canonicalize_report(report: ReviewEvidenceReport) -> ReviewEvidenceReport:
        if not isinstance(report.source, ReviewEvidenceSource):
            raise ValueError("evidence source is invalid")
        if not isinstance(report.status, ReviewEvidenceStatus):
            raise ValueError("evidence status is invalid")
        if not isinstance(report.completed_at, datetime) or report.completed_at.tzinfo is None:
            raise ValueError("evidence completed_at must include a timezone")

        def optional_text(value: str | None) -> str | None:
            if value is None:
                return None
            stripped = value.strip()
            return stripped or None

        findings: list[ReviewEvidenceFindingInput] = []
        for finding in report.findings:
            if not isinstance(finding.severity, ReviewCommentSeverity):
                raise ValueError("evidence finding severity is invalid")
            findings.append(
                ReviewEvidenceFindingInput(
                    tool=finding.tool.strip(),
                    severity=finding.severity,
                    message=finding.message.strip(),
                    rule_id=optional_text(finding.rule_id),
                    target_path=optional_text(finding.target_path),
                    start_line=finding.start_line,
                    end_line=finding.end_line,
                    fingerprint=optional_text(finding.fingerprint),
                )
            )

        return ReviewEvidenceReport(
            source=report.source,
            provider=report.provider.strip(),
            external_run_id=report.external_run_id.strip(),
            commit_sha=report.commit_sha.lower(),
            status=report.status,
            config_version=report.config_version.strip(),
            completed_at=report.completed_at.astimezone(UTC),
            findings=tuple(findings),
            details_url=optional_text(report.details_url),
        )


review_evidence_service = ReviewEvidenceService()
