from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewDecision,
)
from app.models.review_evidence import ReviewEvidenceStatus
from app.services.notification_service import NotificationService
from app.services.review_check_matrix import EVIDENCE_CONTRACT_DIAGNOSTICS


class ReviewNotificationService:
    """Stage durable notifications at concrete review responsibility handoffs."""

    async def review_started(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        reviewer_id: int,
        case_id: int,
    ) -> None:
        await self._notify_author(
            db,
            submission=submission,
            actor_id=reviewer_id,
            title="插件申请已开始审核",
            content="审核员已接手你的插件申请，可在申请详情中查看进度。",
            dedupe_key=f"review:{submission.id}:case:{case_id}:started",
        )

    async def blocking_comment(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        actor_id: int,
        comment_id: int,
        reopened_event_id: int | None = None,
    ) -> None:
        submission = await db.get(PluginSubmission, submission_id)
        if submission is None:
            return
        suffix = (
            f"comment:{comment_id}:reopened:{reopened_event_id}"
            if reopened_event_id is not None
            else f"comment:{comment_id}:blocking"
        )
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title="插件申请需要修改",
            content="审核员提出了阻塞性意见，请查看详情并提交修订。",
            dedupe_key=f"review:{submission.id}:{suffix}",
        )

    async def concluded(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        case_id: int,
        decision: ReviewDecision,
    ) -> None:
        if decision == ReviewDecision.APPROVED:
            title = "插件申请已通过"
            content = "你的插件申请已审核通过。"
        elif decision == ReviewDecision.REJECTED:
            title = "插件申请未通过"
            content = "审核已结束，请查看审核结论。"
        else:
            return
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title=title,
            content=content,
            dedupe_key=f"review:{submission.id}:case:{case_id}:{decision.value}",
        )

    async def automated_check_finished(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        evidence_run_id: int,
        check_id: str,
        status: ReviewEvidenceStatus,
        diagnostic_code: str | None = None,
    ) -> None:
        submission = await db.get(PluginSubmission, submission_id)
        if submission is None:
            return
        if status == ReviewEvidenceStatus.FAILED:
            recipient_id = submission.author_id
            if diagnostic_code in EVIDENCE_CONTRACT_DIAGNOSTICS:
                title = "插件标准验证接入不完整"
                content = (
                    "当前版本的 Actions 未提供 Market 可校验的标准证据。"
                    "请按详情接入标准 Workflow，并提交绑定新 commit 的 Revision。"
                )
            else:
                title = "插件自动检查未通过"
                content = "当前版本存在需要处理的检查项，请查看详情并提交修订。"
            target_url = f"/my/plugins?submission={submission.id}"
        elif status in {
            ReviewEvidenceStatus.ERROR,
            ReviewEvidenceStatus.PASSED,
        }:
            recipient_id = None
            if submission.current_review_case_id is not None:
                recipient_id = await db.scalar(
                    select(PluginReviewCase.opened_by).where(
                        PluginReviewCase.id == submission.current_review_case_id
                    )
                )
            if recipient_id is None:
                return
            if status == ReviewEvidenceStatus.ERROR:
                title = "插件自动检查运行异常"
                content = "自动检查未能正常完成，请在审核工作区查看并重试。"
            else:
                title = "插件自动检查已通过"
                content = "当前版本的自动检查已通过，等待你继续人工审核。"
            target_url = f"/admin/review/workspace?submission={submission.id}"
        else:
            return
        await NotificationService.add_once(
            db,
            user_id=recipient_id,
            type="review_handoff",
            title=title,
            content=content,
            target_url=target_url,
            dedupe_key=(
                f"review:{submission.id}:check:{check_id}:"
                f"evidence:{evidence_run_id}:{status.value.lower()}"
            ),
        )

    async def waiver_applied(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        evidence_run_id: int,
    ) -> None:
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title="插件检查结果已获豁免",
            content="审核员已记录本次 Ruff 检查豁免，原始检查结果仍保留。",
            dedupe_key=f"review:{submission.id}:evidence:{evidence_run_id}:waived",
        )

    async def waiver_revoked(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        evidence_run_id: int,
    ) -> None:
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title="插件检查豁免已撤销",
            content="本次 Ruff 检查重新成为审核阻塞项，请查看申请详情。",
            dedupe_key=f"review:{submission.id}:evidence:{evidence_run_id}:waiver-revoked",
        )

    async def automated_job_failed(
        self,
        db: AsyncSession,
        *,
        snapshot_id: int,
        job_id: int,
    ) -> None:
        snapshot = await db.get(PluginSubmissionSnapshot, snapshot_id)
        if snapshot is None:
            return
        submission = await db.get(PluginSubmission, snapshot.submission_id)
        if submission is None or submission.current_review_case_id is None:
            return
        reviewer_id = await db.scalar(
            select(PluginReviewCase.opened_by).where(
                PluginReviewCase.id == submission.current_review_case_id
            )
        )
        if reviewer_id is None:
            return
        await NotificationService.add_once(
            db,
            user_id=reviewer_id,
            type="review_handoff",
            title="插件自动检查运行失败",
            content="自动检查任务未能完成，请在审核工作区查看失败原因并重试。",
            target_url=f"/admin/review/workspace?submission={submission.id}",
            dedupe_key=f"review:{submission.id}:job:{job_id}:failed",
        )

    @staticmethod
    async def _notify_author(
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        title: str,
        content: str,
        dedupe_key: str,
    ) -> None:
        if submission.author_id == actor_id:
            return
        await NotificationService.add_once(
            db,
            user_id=submission.author_id,
            type="review_handoff",
            title=title,
            content=content,
            target_url=f"/my/plugins?submission={submission.id}",
            dedupe_key=dedupe_key,
        )


review_notification_service = ReviewNotificationService()
