from __future__ import annotations
from app.i18n import tr

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmission,
    PluginSubmissionSnapshot,
)
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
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
    EVIDENCE_CONTRACT_DIAGNOSTICS,
    ReviewCheckMatrixService,
    review_check_matrix_service,
)
from app.services.review_comment_summary import summarize_review_comments


DEGRADED_VERIFICATION_DIAGNOSTICS = frozenset({
    "workflow_missing",
    "workflow_disabled",
    "workflow_not_run",
})


def is_degraded_plugin_verification(check: ReviewCheckRow) -> bool:
    return (
        check.check_id == PLUGIN_VERIFY_CHECK_ID
        and check.execution_state == ReviewCheckExecutionState.IDLE
        and check.diagnostic_code in DEGRADED_VERIFICATION_DIAGNOSTICS
    )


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
            raise ValueError(tr('api.auto.submission_review_service.requestDoesNotExistOrIsMissingSnapshot'))

        comments = review_case.comments if review_case is not None else []
        human_review = summarize_review_comments(comments or [])
        matrix = await self.matrix_service.evaluate(
            db,
            snapshot=submission.current_snapshot,
        )
        automated_check = self._automated_check_summary(matrix.checks)
        blockers: list[ReviewGateIssue] = []
        warnings: list[ReviewGateIssue] = []

        for check in matrix.checks:
            check_issue = self._check_issue(check)
            if check_issue is not None:
                if (
                    check.required
                    and check.blocking
                    and not is_degraded_plugin_verification(check)
                ):
                    blockers.append(check_issue)
                else:
                    warnings.append(check_issue)
            if check.conclusion == ReviewCheckConclusion.WAIVED:
                warnings.append(
                    ReviewGateIssue(
                        code=(
                            f"review_check_waived:{check.check_id}"
                        ),
                        message=tr('api.auto.review_approval_policy.valueFailedButTheAuditorHasRecordedAn', value1=check.label),
                        count=check.finding_count,
                    )
                )

        if human_review.critical:
            blockers.append(
                ReviewGateIssue(
                    code="unresolved_critical",
                    message=tr('api.auto.review_approval_policy.thereAreStillValueUnresolvedCriticalHumanReview', value1=human_review.critical),
                    count=human_review.critical,
                )
            )
        if human_review.major:
            blockers.append(
                ReviewGateIssue(
                    code="unresolved_major",
                    message=tr('api.auto.review_approval_policy.thereAreStillValueUnresolvedMajorManualReview', value1=human_review.major),
                    count=human_review.major,
                    overrideable=True,
                )
            )
        if human_review.minor:
            warnings.append(
                ReviewGateIssue(
                    code="unresolved_minor",
                    message=tr('api.auto.review_approval_policy.thereAreStillValueUnresolvedMinorHumanReview', value1=human_review.minor),
                    count=human_review.minor,
                )
            )
        if human_review.nitpick:
            warnings.append(
                ReviewGateIssue(
                    code="unresolved_nitpick",
                    message=tr('api.auto.review_approval_policy.thereAreStillValueUnresolvedNitpickManualReview', value1=human_review.nitpick),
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
            raise ValueError(tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
        matrix = await self.matrix_service.evaluate(db, snapshot=snapshot)
        return self._automated_check_summary(matrix.checks)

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
                raise ValueError(tr('api.auto.review_approval_policy.theInspectionExemptionHasBeenRevokedPleaseRefresh'))

    @staticmethod
    def _automated_check_summary(checks: list[ReviewCheckRow]) -> AutomatedCheckSummary:
        verification = next(
            (
                check
                for check in checks
                if check.check_id == PLUGIN_VERIFY_CHECK_ID
            ),
            checks[0],
        )
        if verification.execution_state == ReviewCheckExecutionState.QUEUED:
            state = AutomatedCheckState.QUEUED
        elif verification.execution_state == ReviewCheckExecutionState.RUNNING:
            state = AutomatedCheckState.RUNNING
        else:
            state = {
                None: AutomatedCheckState.NOT_STARTED,
                ReviewCheckConclusion.PASSED: AutomatedCheckState.PASSED,
                ReviewCheckConclusion.FAILED: AutomatedCheckState.FAILED,
                ReviewCheckConclusion.WAIVED: AutomatedCheckState.FAILED,
                ReviewCheckConclusion.ERROR: AutomatedCheckState.ERROR,
                ReviewCheckConclusion.STALE: AutomatedCheckState.ERROR,
            }[verification.conclusion]
        return AutomatedCheckSummary(
            state=state,
            finding_count=verification.finding_count,
            evidence_run_id=verification.evidence_run_id,
            waiver=verification.waiver,
            waiver_eligible=verification.waiver_eligible,
        )

    @staticmethod
    def _check_issue(check: ReviewCheckRow) -> ReviewGateIssue | None:
        if is_degraded_plugin_verification(check):
            return ReviewGateIssue(
                code=f"verification_degraded:{check.check_id}",
                message=(
                    tr('api.auto.review_approval_policy.thePlugInRepositoryDoesNotProvideStandard')
                ),
            )
        if check.execution_state in {
            ReviewCheckExecutionState.QUEUED,
            ReviewCheckExecutionState.RUNNING,
        }:
            return ReviewGateIssue(
                code=f"required_check_pending:{check.check_id}",
                message=tr('api.auto.review_approval_policy.valueNotYetCompleted', value1=check.label),
            )
        if check.conclusion is None:
            return ReviewGateIssue(
                code=f"required_check_missing:{check.check_id}",
                message=tr('api.auto.review_approval_policy.theCurrentSnapshotHasNotBeenRunYet', value1=check.label),
            )
        if check.conclusion == ReviewCheckConclusion.FAILED:
            if check.diagnostic_code in EVIDENCE_CONTRACT_DIAGNOSTICS:
                return ReviewGateIssue(
                    code=f"required_check_failed:{check.check_id}",
                    message=(
                        check.diagnostic_message
                        or f"{check.label} 缺少可信的标准验证证据"
                    ),
                )
            return ReviewGateIssue(
                code=f"required_check_failed:{check.check_id}",
                message=tr('api.auto.review_approval_policy.valueFailedValueItems', value1=check.label, value2=check.finding_count),
                count=check.finding_count,
            )
        if check.conclusion == ReviewCheckConclusion.ERROR:
            return ReviewGateIssue(
                code=f"required_check_error:{check.check_id}",
                message=tr('api.auto.review_approval_policy.valueOperationAbnormalityPleaseTryAgain', value1=check.label),
            )
        if check.conclusion == ReviewCheckConclusion.STALE:
            return ReviewGateIssue(
                code=f"required_check_stale:{check.check_id}",
                message=tr('api.auto.review_approval_policy.valueIsAnOldSubmissionAndMustBe', value1=check.label),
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
            blocker.code.startswith("required_check_missing:")
            or blocker.code.startswith("required_check_pending:")
            for blocker in blockers
        ):
            return ReviewApprovalStatus.WAITING
        return ReviewApprovalStatus.BLOCKED


review_approval_policy = ReviewApprovalPolicy()
