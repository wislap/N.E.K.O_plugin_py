from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.services.review_evidence_service import (
    ReviewEvidenceFindingInput,
    ReviewEvidenceReport,
    ReviewEvidenceService,
)


async def record_deterministic_review_evidence(
    db: AsyncSession,
    snapshot_id: int,
    *,
    status: ReviewEvidenceStatus = ReviewEvidenceStatus.PASSED,
    external_run_id: str | None = None,
    findings: tuple[ReviewEvidenceFindingInput, ...] = (),
    diagnostic_code: str | None = None,
) -> None:
    snapshot = await db.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    await ReviewEvidenceService().record_completed_report(
        db,
        snapshot=snapshot,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff",
            external_run_id=external_run_id or f"test-result-{snapshot.id}",
            commit_sha=snapshot.resolved_commit,
            status=status,
            config_version="ruff-v1",
            completed_at=datetime(2026, 7, 19, 12, 0, tzinfo=UTC),
            findings=findings,
            diagnostic_code=diagnostic_code,
        ),
    )
