from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmission,
)
from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_check import RUFF_CHECK_ID
from app.models.review_evidence import ReviewEvidenceWaiver
from app.schemas.review_approval import (
    AutomatedCheckState,
    AutomatedCheckSummary,
    ReviewApprovalGate,
    ReviewApprovalStatus,
    ReviewGateIssue,
)
from app.schemas.review_check import (
    ReviewCheckConclusion,
    ReviewCheckExecutionState,
    ReviewCheckRow,
)
from app.services.review_check_matrix import (
    ReviewCheckMatrixService,
    review_check_matrix_service,
)
from app.services.review_comment_summary import summarize_review_comments


class ReviewApprovalPolicy:
    """Compute the single approval gate for a submission's current snapshot."""

    def __init__(
        self,
        *,
        matrix_service: ReviewCheckMatrixService = review_check_matrix_service,
    ):
        self.matrix_service = matrix_service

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
        matrix = await self.matrix_service.evaluate(
            db,
            snapshot=submission.current_snapshot,
        )
        automated_check = self._legacy_automated_check(matrix.checks)
        blockers: list[ReviewGateIssue] = []
        warnings: list[ReviewGateIssue] = []

        for check in matrix.checks:
            check_issue = self._check_issue(check)
            if check_issue is not None:
                if check.required and check.blocking:
                    blockers.append(check_issue)
                else:
                    warnings.append(check_issue)
            if check.conclusion == ReviewCheckConclusion.WAIVED:
                warnings.append(
                    ReviewGateIssue(
                        code=(
                            "deterministic_check_waived"
                            if check.check_id == RUFF_CHECK_ID
                            else f"review_check_waived:{check.check_id}"
                        ),
                        message=f"{check.label} 未通过，但审核员已记录本次结果豁免",
                        count=check.finding_count,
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
            status=self._gate_status(matrix.checks, blockers),
            can_approve=not blockers,
            override_allowed=override_allowed,
            automated_check=automated_check,
            checks=matrix.checks,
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
        snapshot = await db.get(PluginSubmissionSnapshot, snapshot_id)
        if snapshot is None:
            raise ValueError("投稿快照不存在")
        matrix = await self.matrix_service.evaluate(db, snapshot=snapshot)
        return self._legacy_automated_check(matrix.checks)

    async def lock_active_waiver_for_approval(
        self,
        db: AsyncSession,
        gate: ReviewApprovalGate,
    ) -> None:
        """Serialize approval with revocation of the waiver used by the gate."""

        for check in gate.checks:
            waiver = check.waiver
            if waiver is None:
                continue
            result = await db.execute(
                update(ReviewEvidenceWaiver)
                .where(
                    ReviewEvidenceWaiver.id == waiver.id,
                    ReviewEvidenceWaiver.revoked_at.is_(None),
                )
                .values(reason=ReviewEvidenceWaiver.reason)
            )
            if result.rowcount != 1:
                raise ValueError("检查豁免已被撤销，请刷新审核状态后重试")

    @staticmethod
    def _legacy_automated_check(checks: list[ReviewCheckRow]) -> AutomatedCheckSummary:
        ruff = next(check for check in checks if check.check_id == RUFF_CHECK_ID)
        if ruff.execution_state == ReviewCheckExecutionState.QUEUED:
            state = AutomatedCheckState.QUEUED
        elif ruff.execution_state == ReviewCheckExecutionState.RUNNING:
            state = AutomatedCheckState.RUNNING
        else:
            state = {
                None: AutomatedCheckState.NOT_STARTED,
                ReviewCheckConclusion.PASSED: AutomatedCheckState.PASSED,
                ReviewCheckConclusion.FAILED: AutomatedCheckState.FAILED,
                ReviewCheckConclusion.WAIVED: AutomatedCheckState.FAILED,
                ReviewCheckConclusion.ERROR: AutomatedCheckState.ERROR,
                ReviewCheckConclusion.STALE: AutomatedCheckState.ERROR,
            }[ruff.conclusion]
        return AutomatedCheckSummary(
            state=state,
            finding_count=ruff.finding_count,
            evidence_run_id=ruff.evidence_run_id,
            waiver=ruff.waiver,
            waiver_eligible=ruff.waiver_eligible,
        )

    @staticmethod
    def _check_issue(check: ReviewCheckRow) -> ReviewGateIssue | None:
        legacy = check.check_id == RUFF_CHECK_ID
        if check.execution_state in {
            ReviewCheckExecutionState.QUEUED,
            ReviewCheckExecutionState.RUNNING,
        }:
            return ReviewGateIssue(
                code="deterministic_check_pending"
                if legacy
                else f"required_check_pending:{check.check_id}",
                message="确定性代码检查尚未完成"
                if legacy
                else f"{check.label} 尚未完成",
            )
        if check.conclusion is None:
            return ReviewGateIssue(
                code="deterministic_check_missing"
                if legacy
                else f"required_check_missing:{check.check_id}",
                message=(
                    "当前快照尚未运行确定性代码检查"
                    if legacy
                    else f"当前快照尚未运行 {check.label}"
                ),
            )
        if check.conclusion == ReviewCheckConclusion.FAILED:
            return ReviewGateIssue(
                code="deterministic_check_failed"
                if legacy
                else f"required_check_failed:{check.check_id}",
                message=(
                    f"确定性代码检查未通过（{check.finding_count} 项）"
                    if legacy
                    else f"{check.label} 未通过（{check.finding_count} 项）"
                ),
                count=check.finding_count,
            )
        if check.conclusion == ReviewCheckConclusion.ERROR:
            return ReviewGateIssue(
                code=(
                    "deterministic_check_error"
                    if legacy
                    else f"required_check_error:{check.check_id}"
                ),
                message=(
                    "确定性代码检查运行异常，请重试"
                    if legacy
                    else f"{check.label} 运行异常，请重试"
                ),
            )
        if check.conclusion == ReviewCheckConclusion.STALE:
            return ReviewGateIssue(
                code=f"required_check_stale:{check.check_id}",
                message=f"{check.label} 属于旧提交，必须重新运行",
            )
        return None

    @staticmethod
    def _gate_status(
        checks: list[ReviewCheckRow],
        blockers: list[ReviewGateIssue],
    ) -> ReviewApprovalStatus:
        if not blockers:
            return ReviewApprovalStatus.READY
        if any(
            check.required
            and check.blocking
            and check.execution_state == ReviewCheckExecutionState.IDLE
            and check.conclusion
            in {ReviewCheckConclusion.ERROR, ReviewCheckConclusion.STALE}
            for check in checks
        ):
            return ReviewApprovalStatus.ATTENTION
        if all(
            blocker.code
            in {
                "deterministic_check_missing",
                "deterministic_check_pending",
            }
            or blocker.code.startswith("required_check_missing:")
            or blocker.code.startswith("required_check_pending:")
            for blocker in blockers
        ):
            return ReviewApprovalStatus.WAITING
        return ReviewApprovalStatus.BLOCKED


review_approval_policy = ReviewApprovalPolicy()
