from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmission,
)
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
    ReviewEvidenceWaiver,
)
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.schemas.review_approval import (
    AutomatedCheckState,
    AutomatedCheckSummary,
    ReviewApprovalGate,
    ReviewApprovalStatus,
    ReviewGateIssue,
)
from app.services.review_comment_summary import summarize_review_comments


class ReviewApprovalPolicy:
    """Compute the single approval gate for a submission's current snapshot."""

    async def evaluate(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        review_case: PluginReviewCase | None = None,
    ) -> ReviewApprovalGate:
        if submission.current_snapshot is None:
            raise ValueError("申请不存在或缺少快照")

        comments = review_case.comments if review_case is not None else []
        human_review = summarize_review_comments(comments or [])
        automated_check = await self.automated_check(
            db,
            snapshot_id=submission.current_snapshot.id,
        )
        blockers: list[ReviewGateIssue] = []
        warnings: list[ReviewGateIssue] = []

        automated_issue = self._automated_issue(automated_check)
        if automated_issue is not None:
            blockers.append(automated_issue)
        if automated_check.waiver is not None:
            warnings.append(
                ReviewGateIssue(
                    code="deterministic_check_waived",
                    message="当前 Ruff 检查未通过，但审核员已记录本次结果豁免",
                    count=automated_check.finding_count,
                )
            )

        if human_review.critical:
            blockers.append(
                ReviewGateIssue(
                    code="unresolved_critical",
                    message=f"仍有 {human_review.critical} 条未解决的 Critical 人工审核意见",
                    count=human_review.critical,
                )
            )
        if human_review.major:
            blockers.append(
                ReviewGateIssue(
                    code="unresolved_major",
                    message=f"仍有 {human_review.major} 条未解决的 Major 人工审核意见",
                    count=human_review.major,
                    overrideable=True,
                )
            )
        if human_review.minor:
            warnings.append(
                ReviewGateIssue(
                    code="unresolved_minor",
                    message=f"仍有 {human_review.minor} 条未解决的 Minor 人工审核意见",
                    count=human_review.minor,
                )
            )
        if human_review.nitpick:
            warnings.append(
                ReviewGateIssue(
                    code="unresolved_nitpick",
                    message=f"仍有 {human_review.nitpick} 条未解决的 Nitpick 人工审核意见",
                    count=human_review.nitpick,
                )
            )

        override_allowed = bool(blockers) and all(
            blocker.overrideable for blocker in blockers
        )
        return ReviewApprovalGate(
            status=self._gate_status(automated_check, blockers),
            can_approve=not blockers,
            override_allowed=override_allowed,
            automated_check=automated_check,
            human_review=human_review,
            blockers=blockers,
            warnings=warnings,
        )

    async def automated_check(
        self,
        db: AsyncSession,
        *,
        snapshot_id: int,
    ) -> AutomatedCheckSummary:
        latest_job = (
            await db.scalars(
                select(ReviewJob)
                .where(ReviewJob.snapshot_id == snapshot_id)
                .order_by(ReviewJob.created_at.desc(), ReviewJob.id.desc())
                .limit(1)
            )
        ).first()
        if latest_job is not None:
            if latest_job.status == ReviewJobStatus.QUEUED:
                return AutomatedCheckSummary(state=AutomatedCheckState.QUEUED)
            if latest_job.status == ReviewJobStatus.RUNNING:
                return AutomatedCheckSummary(state=AutomatedCheckState.RUNNING)
            if latest_job.status == ReviewJobStatus.FAILED:
                return AutomatedCheckSummary(state=AutomatedCheckState.ERROR)
            if latest_job.evidence_run_id is not None:
                evidence = await db.get(ReviewEvidenceRun, latest_job.evidence_run_id)
                if evidence is not None:
                    return await self._summarize_evidence(db, evidence)
            return AutomatedCheckSummary(state=AutomatedCheckState.ERROR)

        latest_evidence = (
            await db.scalars(
                select(ReviewEvidenceRun)
                .where(
                    ReviewEvidenceRun.snapshot_id == snapshot_id,
                    ReviewEvidenceRun.source == ReviewEvidenceSource.DETERMINISTIC,
                )
                .order_by(
                    ReviewEvidenceRun.completed_at.desc(),
                    ReviewEvidenceRun.id.desc(),
                )
                .limit(1)
            )
        ).first()
        if latest_evidence is None:
            return AutomatedCheckSummary(state=AutomatedCheckState.NOT_STARTED)
        return await self._summarize_evidence(db, latest_evidence)

    async def lock_active_waiver_for_approval(
        self,
        db: AsyncSession,
        gate: ReviewApprovalGate,
    ) -> None:
        """Serialize approval with revocation of the waiver used by the gate."""

        waiver = gate.automated_check.waiver
        if waiver is None:
            return
        result = await db.execute(
            update(ReviewEvidenceWaiver)
            .where(
                ReviewEvidenceWaiver.id == waiver.id,
                ReviewEvidenceWaiver.revoked_at.is_(None),
            )
            .values(reason=ReviewEvidenceWaiver.reason)
        )
        if result.rowcount != 1:
            raise ValueError("Ruff 豁免已被撤销，请刷新审核状态后重试")

    async def _summarize_evidence(
        self,
        db: AsyncSession,
        evidence: ReviewEvidenceRun,
    ) -> AutomatedCheckSummary:
        finding_count = await db.scalar(
            select(func.count(ReviewEvidenceFinding.id)).where(
                ReviewEvidenceFinding.run_id == evidence.id
            )
        )
        state = {
            ReviewEvidenceStatus.PASSED: AutomatedCheckState.PASSED,
            ReviewEvidenceStatus.FAILED: AutomatedCheckState.FAILED,
            ReviewEvidenceStatus.ERROR: AutomatedCheckState.ERROR,
        }[evidence.status]
        waiver = await db.scalar(
            select(ReviewEvidenceWaiver).where(
                ReviewEvidenceWaiver.evidence_run_id == evidence.id,
                ReviewEvidenceWaiver.revoked_at.is_(None),
            )
        )
        finding_tools = set(
            await db.scalars(
                select(ReviewEvidenceFinding.tool).where(
                    ReviewEvidenceFinding.run_id == evidence.id
                )
            )
        )
        return AutomatedCheckSummary(
            state=state,
            finding_count=finding_count or 0,
            evidence_run_id=evidence.id,
            waiver=waiver,
            waiver_eligible=(
                state == AutomatedCheckState.FAILED
                and waiver is None
                and finding_tools == {"ruff"}
            ),
        )

    @staticmethod
    def _automated_issue(
        automated_check: AutomatedCheckSummary,
    ) -> ReviewGateIssue | None:
        if automated_check.state == AutomatedCheckState.NOT_STARTED:
            return ReviewGateIssue(
                code="deterministic_check_missing",
                message="当前快照尚未运行确定性代码检查",
            )
        if automated_check.state in {
            AutomatedCheckState.QUEUED,
            AutomatedCheckState.RUNNING,
        }:
            return ReviewGateIssue(
                code="deterministic_check_pending",
                message="确定性代码检查尚未完成",
            )
        if automated_check.state == AutomatedCheckState.FAILED:
            if automated_check.waiver is not None:
                return None
            return ReviewGateIssue(
                code="deterministic_check_failed",
                message=f"确定性代码检查未通过（{automated_check.finding_count} 项）",
                count=automated_check.finding_count,
            )
        if automated_check.state == AutomatedCheckState.ERROR:
            return ReviewGateIssue(
                code="deterministic_check_error",
                message="确定性代码检查运行异常，请重试",
            )
        return None

    @staticmethod
    def _gate_status(
        automated_check: AutomatedCheckSummary,
        blockers: list[ReviewGateIssue],
    ) -> ReviewApprovalStatus:
        if not blockers:
            return ReviewApprovalStatus.READY
        if automated_check.state == AutomatedCheckState.ERROR:
            return ReviewApprovalStatus.ATTENTION
        if (
            automated_check.state
            in {
                AutomatedCheckState.NOT_STARTED,
                AutomatedCheckState.QUEUED,
                AutomatedCheckState.RUNNING,
            }
            and all(
                blocker.code
                in {"deterministic_check_missing", "deterministic_check_pending"}
                for blocker in blockers
            )
        ):
            return ReviewApprovalStatus.WAITING
        return ReviewApprovalStatus.BLOCKED

review_approval_policy = ReviewApprovalPolicy()
