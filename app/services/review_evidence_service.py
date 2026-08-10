from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.git import FULL_GIT_COMMIT
from app.models.plugin_submission import PluginSubmissionSnapshot, ReviewCommentSeverity
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
)
from app.services.review_check_catalog import ReviewCheckCatalog, review_check_catalog

MAX_FINDINGS_PER_REPORT = 500


class ReviewEvidenceConflictError(ValueError):
    diagnostic_code = "review_evidence_conflict"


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
    check_id: str = PLUGIN_VERIFY_CHECK_ID
    diagnostic_code: str | None = None
    # Ephemeral worker orchestration hint. It is intentionally excluded from
    # canonicalization, report digests, and persisted evidence.
    retryable: bool = False


class ReviewEvidenceService:
    """Persist immutable, commit-bound evidence behind one narrow interface."""

    load_options = (selectinload(ReviewEvidenceRun.findings),)

    def __init__(
        self,
        *,
        catalog: ReviewCheckCatalog = review_check_catalog,
    ) -> None:
        self.catalog = catalog

    async def record_completed_report(
        self,
        db: AsyncSession,
        *,
        snapshot: PluginSubmissionSnapshot,
        report: ReviewEvidenceReport,
    ) -> ReviewEvidenceRun:
        snapshot_id = snapshot.id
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
            snapshot = await db.get(PluginSubmissionSnapshot, snapshot_id)
            if snapshot is None:
                raise ValueError("submission snapshot no longer exists") from None
            canonical = self._canonicalize_report(report)
            replayed, replay_report = await self._find_external_run_candidate(
                db,
                canonical,
            )
            if (
                replayed is not None
                and await self._can_reuse_external_run(
                    db,
                    existing=replayed,
                    snapshot=snapshot,
                    report=replay_report,
                    report_digest=self._report_digest(replay_report),
                )
            ):
                await self._enrich_diagnostic(
                    db,
                    existing=replayed,
                    report=replay_report,
                    commit=True,
                )
                return replayed
            raise ReviewEvidenceConflictError(
                "external run id was already used for different evidence"
            ) from None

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
        existing, replay_report = await self._find_external_run_candidate(
            db,
            canonical,
        )
        if existing is not None:
            if not await self._can_reuse_external_run(
                db,
                existing=existing,
                snapshot=snapshot,
                report=replay_report,
                report_digest=self._report_digest(replay_report),
            ):
                raise ReviewEvidenceConflictError(
                    "external run id was already used for different evidence"
                )
            await self._enrich_diagnostic(
                db,
                existing=existing,
                report=replay_report,
                commit=False,
            )
            return existing

        run = ReviewEvidenceRun(
            snapshot_id=snapshot.id,
            check_id=canonical.check_id,
            source=canonical.source,
            provider=canonical.provider,
            external_run_id=canonical.external_run_id,
            commit_sha=canonical.commit_sha,
            status=canonical.status,
            config_version=canonical.config_version,
            diagnostic_code=canonical.diagnostic_code,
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
            .order_by(
                ReviewEvidenceRun.completed_at.desc(), ReviewEvidenceRun.id.desc()
            )
        )
        return list(result.scalars().all())

    async def list_for_target(
        self,
        db: AsyncSession,
        snapshot: PluginSubmissionSnapshot,
    ) -> tuple[int, str | None, list[ReviewEvidenceRun]]:
        """Return the latest evidence for this immutable repository target.

        Metadata-only revisions create a new snapshot without changing the
        repository or commit. Their evidence remains bound to the snapshot
        where it was recorded, while this read model explicitly projects that
        evidence onto the equivalent current target.
        """
        source_snapshot_id = snapshot.id
        if snapshot.resolved_commit and snapshot.repo_owner and snapshot.repo_name:
            source_snapshot_id = (
                await db.scalar(
                    select(PluginSubmissionSnapshot.id)
                    .join(
                        ReviewEvidenceRun,
                        ReviewEvidenceRun.snapshot_id == PluginSubmissionSnapshot.id,
                    )
                    .where(
                        PluginSubmissionSnapshot.submission_id == snapshot.submission_id,
                        PluginSubmissionSnapshot.revision_number
                        <= snapshot.revision_number,
                        func.lower(PluginSubmissionSnapshot.repo_owner)
                        == snapshot.repo_owner.lower(),
                        func.lower(PluginSubmissionSnapshot.repo_name)
                        == snapshot.repo_name.lower(),
                        func.lower(PluginSubmissionSnapshot.resolved_commit)
                        == snapshot.resolved_commit.lower(),
                    )
                    .order_by(
                        PluginSubmissionSnapshot.revision_number.desc(),
                        PluginSubmissionSnapshot.id.desc(),
                    )
                    .limit(1)
                )
                or snapshot.id
            )
        reuse_reason = None
        if source_snapshot_id != snapshot.id:
            previous = await db.scalar(
                select(PluginSubmissionSnapshot)
                .where(
                    PluginSubmissionSnapshot.submission_id
                    == snapshot.submission_id,
                    PluginSubmissionSnapshot.revision_number
                    < snapshot.revision_number,
                )
                .order_by(
                    PluginSubmissionSnapshot.revision_number.desc(),
                    PluginSubmissionSnapshot.id.desc(),
                )
                .limit(1)
            )
            if previous is not None and self._target_key(previous) == self._target_key(
                snapshot
            ):
                reuse_reason = "same_target_metadata_revision"
        return (
            source_snapshot_id,
            reuse_reason,
            await self.list_for_snapshot(db, source_snapshot_id),
        )

    @staticmethod
    def _target_key(snapshot: PluginSubmissionSnapshot) -> tuple[str, str, str]:
        return (
            (snapshot.repo_owner or "").lower(),
            (snapshot.repo_name or "").lower(),
            (snapshot.resolved_commit or "").lower(),
        )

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

    async def _find_external_run_candidate(
        self,
        db: AsyncSession,
        report: ReviewEvidenceReport,
    ) -> tuple[ReviewEvidenceRun | None, ReviewEvidenceReport]:
        existing = await self._find_external_run(db, report)
        if existing is not None:
            return existing, report
        legacy_report = self._attempt_one_legacy_report(report)
        if legacy_report is None:
            return None, report
        return await self._find_external_run(db, legacy_report), legacy_report

    @staticmethod
    def _attempt_one_legacy_report(
        report: ReviewEvidenceReport,
    ) -> ReviewEvidenceReport | None:
        if (
            report.source is not ReviewEvidenceSource.DETERMINISTIC
            or report.provider != "github-actions"
        ):
            return None
        run_id, separator, attempt = report.external_run_id.rpartition(":")
        if separator != ":" or attempt != "1" or not run_id.isdecimal():
            return None
        return replace(report, external_run_id=run_id)

    async def _can_reuse_external_run(
        self,
        db: AsyncSession,
        *,
        existing: ReviewEvidenceRun,
        snapshot: PluginSubmissionSnapshot,
        report: ReviewEvidenceReport,
        report_digest: str,
    ) -> bool:
        if not self._matches_report(existing, report, report_digest):
            return False
        source_snapshot = await db.get(
            PluginSubmissionSnapshot,
            existing.snapshot_id,
        )
        source_target = self._target_key(source_snapshot) if source_snapshot else None
        current_target = self._target_key(snapshot)
        return (
            source_snapshot is not None
            and source_snapshot.submission_id == snapshot.submission_id
            and source_target is not None
            and all(source_target)
            and source_target == current_target
        )

    async def _enrich_diagnostic(
        self,
        db: AsyncSession,
        *,
        existing: ReviewEvidenceRun,
        report: ReviewEvidenceReport,
        commit: bool,
    ) -> None:
        """Backfill diagnostics on evidence written before diagnostics existed."""
        if report.diagnostic_code is None:
            return
        desired_digest = self._report_digest(report)
        if existing.diagnostic_code is not None:
            if (
                existing.diagnostic_code != report.diagnostic_code
                or existing.report_digest != desired_digest
            ):
                raise ReviewEvidenceConflictError(
                    "external run id was already used for different evidence"
                )
            return
        previous_digest = existing.report_digest
        result = await db.execute(
            update(ReviewEvidenceRun)
            .where(
                ReviewEvidenceRun.id == existing.id,
                ReviewEvidenceRun.diagnostic_code.is_(None),
                ReviewEvidenceRun.report_digest == previous_digest,
            )
            .values(
                diagnostic_code=report.diagnostic_code,
                report_digest=desired_digest,
            )
            .execution_options(synchronize_session="fetch")
        )
        if result.rowcount != 1:
            await db.refresh(existing)
            if (
                existing.diagnostic_code != report.diagnostic_code
                or existing.report_digest != desired_digest
            ):
                raise ReviewEvidenceConflictError(
                    "external run id was already used for different evidence"
                )
        if commit:
            await db.commit()
        else:
            await db.flush()

    @staticmethod
    def _validate_report(
        snapshot: PluginSubmissionSnapshot,
        report: ReviewEvidenceReport,
    ) -> None:
        snapshot_commit = (snapshot.resolved_commit or "").lower()
        report_commit = report.commit_sha
        if not FULL_GIT_COMMIT.fullmatch(snapshot_commit):
            raise ValueError(
                "snapshot must have a full immutable commit before evidence can be recorded"
            )
        if report_commit != snapshot_commit:
            raise ValueError(
                "evidence commit does not match the submission snapshot commit"
            )
        for label, value, limit in (
            ("check_id", report.check_id, 120),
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
            if finding.end_line is not None and finding.end_line < (
                finding.start_line or 1
            ):
                raise ValueError("evidence finding end_line precedes start_line")

    @staticmethod
    def _report_digest(report: ReviewEvidenceReport) -> str:
        return ReviewEvidenceService._digest_payload(
            ReviewEvidenceService._report_payload(report, include_check_id=True)
        )

    @staticmethod
    def _legacy_report_digest(report: ReviewEvidenceReport) -> str:
        """Digest shape used before evidence was assigned a stable check id."""
        return ReviewEvidenceService._digest_payload(
            ReviewEvidenceService._report_payload(report, include_check_id=False)
        )

    @staticmethod
    def _pre_diagnostic_report_digests(
        report: ReviewEvidenceReport,
    ) -> set[str]:
        """Digest shapes written before diagnostic codes became persistent."""
        return {
            ReviewEvidenceService._digest_payload(
                ReviewEvidenceService._report_payload(
                    report,
                    include_check_id=include_check_id,
                    include_diagnostic_code=False,
                )
            )
            for include_check_id in (True, False)
        }

    @staticmethod
    def _report_payload(
        report: ReviewEvidenceReport,
        *,
        include_check_id: bool,
        include_diagnostic_code: bool = True,
    ) -> dict[str, object]:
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
        if include_diagnostic_code and report.diagnostic_code is not None:
            payload["diagnostic_code"] = report.diagnostic_code
        if include_check_id:
            payload["check_id"] = report.check_id
        return payload

    @staticmethod
    def _digest_payload(payload: dict[str, object]) -> str:
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @staticmethod
    def _matches_report(
        existing: ReviewEvidenceRun,
        report: ReviewEvidenceReport,
        report_digest: str,
    ) -> bool:
        if existing.check_id != report.check_id:
            return False
        if (
            existing.diagnostic_code is not None
            and report.diagnostic_code is not None
            and existing.diagnostic_code != report.diagnostic_code
        ):
            return False
        compatible_reports = [report]
        if report.diagnostic_code is None and existing.diagnostic_code is not None:
            compatible_reports.append(
                replace(report, diagnostic_code=existing.diagnostic_code)
            )
        compatible_digests = {report_digest}
        for compatible_report in compatible_reports:
            compatible_digests.add(
                ReviewEvidenceService._legacy_report_digest(compatible_report)
            )
            if existing.diagnostic_code is None:
                compatible_digests.update(
                    ReviewEvidenceService._pre_diagnostic_report_digests(
                        compatible_report
                    )
                )
            else:
                compatible_digests.add(
                    ReviewEvidenceService._report_digest(compatible_report)
                )
        return existing.report_digest in compatible_digests

    def _canonicalize_report(self, report: ReviewEvidenceReport) -> ReviewEvidenceReport:
        if not isinstance(report.source, ReviewEvidenceSource):
            raise ValueError("evidence source is invalid")
        if not isinstance(report.status, ReviewEvidenceStatus):
            raise ValueError("evidence status is invalid")
        if (
            not isinstance(report.completed_at, datetime)
            or report.completed_at.tzinfo is None
        ):
            raise ValueError("evidence completed_at must include a timezone")

        def optional_text(value: str | None) -> str | None:
            if value is None:
                return None
            stripped = value.strip()
            return stripped or None

        diagnostic_code = optional_text(report.diagnostic_code)
        if diagnostic_code is not None and len(diagnostic_code) > 80:
            raise ValueError("evidence diagnostic_code is too long")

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
            check_id=self.catalog.require(report.check_id).check_id,
            source=report.source,
            provider=report.provider.strip(),
            external_run_id=report.external_run_id.strip(),
            commit_sha=report.commit_sha.lower(),
            status=report.status,
            config_version=report.config_version.strip(),
            completed_at=report.completed_at.astimezone(UTC),
            findings=tuple(findings),
            details_url=optional_text(report.details_url),
            diagnostic_code=diagnostic_code,
        )


review_evidence_service = ReviewEvidenceService()
