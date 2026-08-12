from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceStatus,
    ReviewEvidenceWaiver,
)
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.schemas.review_check import (
    ReviewCheckConclusion,
    ReviewCheckExecutionState,
    ReviewCheckMatrix,
    ReviewCheckRow,
)
from app.services.review_check_catalog import (
    ReviewCheckCatalog,
    ReviewCheckDefinition,
    review_check_catalog,
)

DIAGNOSTIC_MESSAGES = {
    "workflow_missing": "仓库缺少标准 .github/workflows/verify.yml",
    "workflow_disabled": "标准验证 workflow 已被禁用",
    "workflow_not_run": "标准验证 workflow 尚未为当前 commit 运行",
    "workflow_running": "GitHub Actions 正在运行",
    "workflow_failed": "GitHub Actions 验证未通过，请打开运行详情查看日志",
    "workflow_not_standard": "Workflow 已运行，但没有调用 N.E.K.O 标准验证器",
    "workflow_evidence_missing": "标准 Workflow 没有生成 Market 验证证据",
    "workflow_evidence_invalid": "Market 验证证据格式无效或已损坏",
    "workflow_evidence_mismatch": "Market 验证证据与当前 commit 不匹配",
    "github_rate_limited": "GitHub API 请求额度已用尽，系统会在额度恢复后重试",
    "github_request_rejected": "GitHub 拒绝了验证请求，请检查仓库访问权限",
    "github_unavailable": "GitHub API 暂时不可用，系统正在重试",
    "review_evidence_conflict": (
        "审核证据身份冲突，Market 已拒绝保存，请联系维护者"
    ),
    "review_persistence_failed": "Market 保存验证结果失败，请稍后重新读取",
    "verification_error": "自动检查执行异常，请稍后重试",
}

EVIDENCE_CONTRACT_DIAGNOSTICS = frozenset({
    "workflow_not_standard",
    "workflow_evidence_missing",
    "workflow_evidence_invalid",
    "workflow_evidence_mismatch",
})

AUTHOR_ACTION_DIAGNOSTICS = frozenset({
    "github_request_rejected",
    "workflow_failed",
})


def is_author_action_diagnostic(diagnostic_code: str | None) -> bool:
    return diagnostic_code in AUTHOR_ACTION_DIAGNOSTICS


@dataclass(frozen=True)
class _CheckCandidate:
    job: ReviewJob | None = None
    evidence: ReviewEvidenceRun | None = None
    conclusion: ReviewCheckConclusion | None = None
    failure_message: str | None = None


class ReviewCheckMatrixService:
    """Project jobs, evidence, and waivers into one policy-ready check matrix."""

    def __init__(self, *, catalog: ReviewCheckCatalog = review_check_catalog):
        self.catalog = catalog

    async def evaluate(
        self,
        db: AsyncSession,
        *,
        snapshot: PluginSubmissionSnapshot,
    ) -> ReviewCheckMatrix:
        return (await self.evaluate_many(db, snapshots=[snapshot]))[snapshot.id]

    async def evaluate_many(
        self,
        db: AsyncSession,
        *,
        snapshots: list[PluginSubmissionSnapshot],
    ) -> dict[int, ReviewCheckMatrix]:
        if not snapshots:
            return {}
        definitions = self.catalog.all()
        check_ids = [definition.check_id for definition in definitions]
        submission_ids = {snapshot.submission_id for snapshot in snapshots}
        repository_snapshots = list(
            await db.scalars(
                select(PluginSubmissionSnapshot).where(
                    PluginSubmissionSnapshot.submission_id.in_(submission_ids)
                )
            )
        )

        def target_key(snapshot: PluginSubmissionSnapshot) -> tuple[object, ...]:
            return (
                snapshot.submission_id,
                (snapshot.repo_owner or "").lower(),
                (snapshot.repo_name or "").lower(),
                (snapshot.resolved_commit or "").lower(),
            )

        source_ids_by_snapshot = {
            snapshot.id: {
                candidate.id
                for candidate in repository_snapshots
                if target_key(candidate) == target_key(snapshot)
                and candidate.revision_number <= snapshot.revision_number
            }
            for snapshot in snapshots
        }
        source_snapshot_ids = {
            source_id
            for source_ids in source_ids_by_snapshot.values()
            for source_id in source_ids
        }
        ranked_jobs = (
            select(
                ReviewJob.id.label("job_id"),
                func.row_number()
                .over(
                    partition_by=(ReviewJob.snapshot_id, ReviewJob.check_id),
                    order_by=(ReviewJob.created_at.desc(), ReviewJob.id.desc()),
                )
                .label("rank"),
            )
            .where(
                ReviewJob.snapshot_id.in_(source_snapshot_ids),
                ReviewJob.check_id.in_(check_ids),
            )
            .subquery()
        )
        jobs = list(
            await db.scalars(
                select(ReviewJob)
                .join(ranked_jobs, ranked_jobs.c.job_id == ReviewJob.id)
                .where(ranked_jobs.c.rank == 1)
            )
        )
        linked_evidence_ids = {
            job.evidence_run_id for job in jobs if job.evidence_run_id is not None
        }
        ranked_evidence = (
            select(
                ReviewEvidenceRun.id.label("evidence_id"),
                func.row_number()
                .over(
                    partition_by=(
                        ReviewEvidenceRun.snapshot_id,
                        ReviewEvidenceRun.check_id,
                    ),
                    order_by=(
                        ReviewEvidenceRun.completed_at.desc(),
                        ReviewEvidenceRun.id.desc(),
                    ),
                )
                .label("rank"),
            )
            .where(
                ReviewEvidenceRun.snapshot_id.in_(source_snapshot_ids),
                ReviewEvidenceRun.check_id.in_(check_ids),
            )
            .subquery()
        )
        evidence_runs = list(
            await db.scalars(
                select(ReviewEvidenceRun)
                .where(
                    or_(
                        ReviewEvidenceRun.id.in_(linked_evidence_ids),
                        ReviewEvidenceRun.id.in_(
                            select(ranked_evidence.c.evidence_id).where(
                                ranked_evidence.c.rank == 1
                            )
                        ),
                    )
                )
                .order_by(
                    ReviewEvidenceRun.completed_at.desc(),
                    ReviewEvidenceRun.id.desc(),
                )
            )
        )
        latest_jobs_by_source = {
            (job.snapshot_id, job.check_id): job for job in jobs
        }
        latest_evidence: dict[tuple[int, str], ReviewEvidenceRun] = {}
        for evidence in evidence_runs:
            latest_evidence.setdefault(
                (evidence.snapshot_id, evidence.check_id),
                evidence,
            )
        evidence_by_id = {evidence.id: evidence for evidence in evidence_runs}
        candidates = {}
        for snapshot in snapshots:
            source_ids = source_ids_by_snapshot[snapshot.id]
            for definition in definitions:
                relevant_jobs = [
                    latest_jobs_by_source[(source_id, definition.check_id)]
                    for source_id in source_ids
                    if (source_id, definition.check_id) in latest_jobs_by_source
                ]
                latest_job = max(
                    relevant_jobs,
                    key=lambda job: (job.created_at, job.id),
                    default=None,
                )
                relevant_evidence = [
                    latest_evidence[(source_id, definition.check_id)]
                    for source_id in source_ids
                    if (source_id, definition.check_id) in latest_evidence
                ]
                newest_evidence = max(
                    relevant_evidence,
                    key=lambda run: (run.completed_at, run.id),
                    default=None,
                )
                candidates[(snapshot.id, definition.check_id)] = self._candidate(
                    latest_job,
                    newest_evidence,
                    evidence_by_id,
                )
        selected_evidence_ids = {
            candidate.evidence.id
            for candidate in candidates.values()
            if candidate.evidence is not None
        }
        finding_counts: dict[int, int] = defaultdict(int)
        finding_tools: dict[int, set[str]] = defaultdict(set)
        waivers: dict[int, ReviewEvidenceWaiver] = {}
        if selected_evidence_ids:
            finding_rows = (
                await db.execute(
                    select(
                        ReviewEvidenceFinding.run_id,
                        ReviewEvidenceFinding.tool,
                    ).where(ReviewEvidenceFinding.run_id.in_(selected_evidence_ids))
                )
            ).all()
            for run_id, tool in finding_rows:
                finding_counts[run_id] += 1
                finding_tools[run_id].add(tool)
            active_waivers = list(
                await db.scalars(
                    select(ReviewEvidenceWaiver).where(
                        ReviewEvidenceWaiver.evidence_run_id.in_(selected_evidence_ids),
                        ReviewEvidenceWaiver.revoked_at.is_(None),
                    )
                )
            )
            waivers = {waiver.evidence_run_id: waiver for waiver in active_waivers}

        return {
            snapshot.id: ReviewCheckMatrix(
                snapshot_id=snapshot.id,
                commit_sha=(snapshot.resolved_commit or "").lower(),
                checks=[
                    self._row(
                        definition,
                        snapshot=snapshot,
                        candidate=candidates[(snapshot.id, definition.check_id)],
                        finding_counts=finding_counts,
                        finding_tools=finding_tools,
                        waivers=waivers,
                    )
                    for definition in definitions
                ],
            )
            for snapshot in snapshots
        }

    @staticmethod
    def _candidate(
        latest_job: ReviewJob | None,
        latest_evidence: ReviewEvidenceRun | None,
        evidence_by_id: dict[int, ReviewEvidenceRun],
    ) -> _CheckCandidate:
        if latest_job is None:
            return _CheckCandidate(evidence=latest_evidence)
        if latest_job.status == ReviewJobStatus.QUEUED:
            return _CheckCandidate(job=latest_job, evidence=latest_evidence)
        if latest_job.status == ReviewJobStatus.RUNNING:
            return _CheckCandidate(job=latest_job, evidence=latest_evidence)

        job_time = latest_job.completed_at or latest_job.updated_at
        if (
            latest_evidence is not None
            and job_time is not None
            and latest_evidence.completed_at > job_time
        ):
            return _CheckCandidate(evidence=latest_evidence)
        if latest_job.status == ReviewJobStatus.FAILED:
            return _CheckCandidate(
                job=latest_job,
                conclusion=ReviewCheckConclusion.ERROR,
                failure_message=latest_job.failure_message,
            )
        evidence = (
            evidence_by_id.get(latest_job.evidence_run_id)
            if latest_job.evidence_run_id is not None
            else None
        )
        if evidence is None:
            return _CheckCandidate(
                job=latest_job,
                conclusion=ReviewCheckConclusion.ERROR,
            )
        return _CheckCandidate(job=latest_job, evidence=evidence)

    @staticmethod
    def _row(
        definition: ReviewCheckDefinition,
        *,
        snapshot: PluginSubmissionSnapshot,
        candidate: _CheckCandidate,
        finding_counts: dict[int, int],
        finding_tools: dict[int, set[str]],
        waivers: dict[int, ReviewEvidenceWaiver],
    ) -> ReviewCheckRow:
        evidence = candidate.evidence
        waiver = waivers.get(evidence.id) if evidence is not None else None
        finding_count = (
            finding_counts.get(evidence.id, 0) if evidence is not None else 0
        )
        execution_state = ReviewCheckExecutionState.IDLE
        if candidate.job is not None:
            if candidate.job.status == ReviewJobStatus.QUEUED:
                execution_state = ReviewCheckExecutionState.QUEUED
            elif candidate.job.status == ReviewJobStatus.RUNNING:
                execution_state = ReviewCheckExecutionState.RUNNING
        conclusion = candidate.conclusion
        if conclusion is None and evidence is not None:
            if evidence.commit_sha.lower() != (snapshot.resolved_commit or "").lower():
                conclusion = ReviewCheckConclusion.STALE
            elif evidence.status == ReviewEvidenceStatus.PASSED:
                conclusion = ReviewCheckConclusion.PASSED
            elif evidence.status == ReviewEvidenceStatus.ERROR:
                conclusion = ReviewCheckConclusion.ERROR
            elif waiver is not None:
                conclusion = ReviewCheckConclusion.WAIVED
            else:
                conclusion = ReviewCheckConclusion.FAILED
        diagnostic_code = (
            candidate.job.diagnostic_code if candidate.job is not None else None
        )
        if diagnostic_code is None and evidence is not None:
            diagnostic_code = evidence.diagnostic_code
        if diagnostic_code is None and conclusion == ReviewCheckConclusion.FAILED:
            diagnostic_code = "workflow_failed"
        if diagnostic_code is None and conclusion == ReviewCheckConclusion.ERROR:
            diagnostic_code = "verification_error"
        details_url = (
            candidate.job.details_url if candidate.job is not None else None
        ) or (evidence.details_url if evidence is not None else None)
        last_checked_at = None
        if candidate.job is not None and candidate.job.attempt_count > 0:
            last_checked_at = candidate.job.completed_at or candidate.job.updated_at
        elif evidence is not None:
            last_checked_at = evidence.completed_at
        return ReviewCheckRow(
            check_id=definition.check_id,
            label=definition.label,
            category=definition.category,
            required=definition.required,
            blocking=definition.blocking,
            waivable=definition.waivable,
            waiver_eligible=(
                conclusion == ReviewCheckConclusion.FAILED
                and definition.waivable
                and evidence is not None
                and finding_tools.get(evidence.id, set()) == {"ruff"}
            ),
            execution_state=execution_state,
            conclusion=conclusion,
            finding_count=finding_count,
            job_id=candidate.job.id if candidate.job else None,
            attempt_count=candidate.job.attempt_count if candidate.job else 0,
            max_attempts=(
                min(
                    settings.REVIEW_JOB_MAX_ATTEMPTS,
                    settings.REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS,
                )
                if diagnostic_code == "workflow_not_run"
                else settings.REVIEW_JOB_MAX_ATTEMPTS
            ),
            next_retry_at=(
                candidate.job.next_attempt_at if candidate.job is not None else None
            ),
            evidence_run_id=evidence.id if evidence else None,
            config_version=evidence.config_version if evidence else None,
            completed_at=evidence.completed_at if evidence else None,
            waiver=waiver,
            failure_message=candidate.failure_message,
            diagnostic_code=diagnostic_code,
            diagnostic_message=DIAGNOSTIC_MESSAGES.get(diagnostic_code),
            details_url=details_url,
            last_checked_at=last_checked_at,
        )


review_check_matrix_service = ReviewCheckMatrixService()
