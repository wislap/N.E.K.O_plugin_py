from __future__ import annotations
from app.i18n import tr

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, and_, case, cast, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import (
    PluginReviewEvent,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewEventType,
)
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceStatus,
    ReviewEvidenceWaiver,
)
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.schemas.review_timeline import (
    ReviewTimelineActor,
    ReviewTimelineItem,
    ReviewTimelineKind,
    ReviewTimelineNextActor,
)


_EVENT_KINDS = {
    ReviewEventType.DRAFT_CREATED: ReviewTimelineKind.DRAFT_CREATED,
    ReviewEventType.DRAFT_UPDATED: ReviewTimelineKind.REVISION_CREATED,
    ReviewEventType.SUBMITTED: ReviewTimelineKind.SUBMITTED,
    ReviewEventType.REVIEW_STARTED: ReviewTimelineKind.REVIEW_STARTED,
    ReviewEventType.COMMENTED: ReviewTimelineKind.COMMENTED,
    ReviewEventType.COMMENT_UPDATED: ReviewTimelineKind.COMMENT_UPDATED,
    ReviewEventType.COMMENT_RESOLVED: ReviewTimelineKind.COMMENT_RESOLVED,
    ReviewEventType.COMMENT_REOPENED: ReviewTimelineKind.COMMENT_REOPENED,
    ReviewEventType.APPROVED: ReviewTimelineKind.APPROVED,
    ReviewEventType.REJECTED: ReviewTimelineKind.REJECTED,
    ReviewEventType.CLOSED: ReviewTimelineKind.CLOSED,
    ReviewEventType.REOPENED: ReviewTimelineKind.REOPENED,
    ReviewEventType.WITHDRAWN: ReviewTimelineKind.WITHDRAWN,
}

_NEXT_ACTOR_BY_EVENT = {
    ReviewEventType.DRAFT_CREATED: ReviewTimelineNextActor.AUTHOR,
    ReviewEventType.SUBMITTED: ReviewTimelineNextActor.SYSTEM,
    ReviewEventType.DRAFT_UPDATED: ReviewTimelineNextActor.SYSTEM,
    ReviewEventType.REVIEW_STARTED: ReviewTimelineNextActor.REVIEWER,
    ReviewEventType.COMMENT_RESOLVED: ReviewTimelineNextActor.REVIEWER,
    ReviewEventType.APPROVED: ReviewTimelineNextActor.NONE,
    ReviewEventType.REJECTED: ReviewTimelineNextActor.NONE,
    ReviewEventType.CLOSED: ReviewTimelineNextActor.NONE,
    ReviewEventType.REOPENED: ReviewTimelineNextActor.REVIEWER,
    ReviewEventType.WITHDRAWN: ReviewTimelineNextActor.NONE,
}

_SORT_ORDER = {
    ReviewTimelineKind.DRAFT_CREATED: 10,
    ReviewTimelineKind.REVISION_CREATED: 20,
    ReviewTimelineKind.SUBMITTED: 30,
    ReviewTimelineKind.CHECK_QUEUED: 40,
    ReviewTimelineKind.CHECK_STARTED: 50,
    ReviewTimelineKind.CHECK_COMPLETED: 60,
    ReviewTimelineKind.CHECK_FAILED: 60,
    ReviewTimelineKind.REVIEW_STARTED: 70,
    ReviewTimelineKind.COMMENTED: 80,
    ReviewTimelineKind.COMMENT_UPDATED: 81,
    ReviewTimelineKind.COMMENT_RESOLVED: 82,
    ReviewTimelineKind.COMMENT_REOPENED: 83,
    ReviewTimelineKind.WAIVER_CREATED: 90,
    ReviewTimelineKind.WAIVER_REVOKED: 91,
    ReviewTimelineKind.APPROVED: 100,
    ReviewTimelineKind.REJECTED: 100,
    ReviewTimelineKind.CLOSED: 100,
    ReviewTimelineKind.REOPENED: 100,
    ReviewTimelineKind.WITHDRAWN: 100,
}


class ReviewTimelineService:
    """Project persisted review facts into one read-only chronological stream."""

    async def list_for_submission(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        include_internal_details: bool,
        limit: int = 200,
        cursor: str | None = None,
    ) -> list[ReviewTimelineItem]:
        cursor_key = self.decode_cursor(cursor) if cursor else None
        snapshot_ids = list(
            (
                await db.scalars(
                    select(PluginSubmissionSnapshot.id).where(
                        PluginSubmissionSnapshot.submission_id == submission.id
                    )
                )
            ).all()
        )
        source_limit = limit + 1
        items: list[ReviewTimelineItem] = []
        items.extend(
            await self._event_items(
                db,
                submission,
                limit=source_limit,
                cursor_key=cursor_key,
            )
        )
        if snapshot_ids:
            items.extend(
                await self._job_items(
                    db,
                    submission=submission,
                    snapshot_ids=snapshot_ids,
                    include_internal_details=include_internal_details,
                    limit=source_limit,
                    cursor_key=cursor_key,
                )
            )
            items.extend(
                await self._evidence_items(
                    db,
                    submission=submission,
                    snapshot_ids=snapshot_ids,
                    limit=source_limit,
                    cursor_key=cursor_key,
                )
            )
            items.extend(
                await self._waiver_items(
                    db,
                    submission=submission,
                    snapshot_ids=snapshot_ids,
                    limit=source_limit,
                    cursor_key=cursor_key,
                )
            )
        items.sort(
            key=self.sort_key
        )
        if cursor_key is not None:
            items = [
                item
                for item in items
                if self.sort_key(item) < cursor_key
            ]
        return items[-limit:]

    @staticmethod
    def sort_key(item: ReviewTimelineItem) -> tuple[datetime, int, str]:
        return item.occurred_at, _SORT_ORDER[item.kind], item.id

    @classmethod
    def encode_cursor(cls, item: ReviewTimelineItem) -> str:
        occurred_at, kind_order, item_id = cls.sort_key(item)
        return f"{occurred_at.isoformat()}::{kind_order}::{item_id}"

    @staticmethod
    def decode_cursor(cursor: str) -> tuple[datetime, int, str]:
        try:
            occurred_at_raw, kind_order_raw, item_id = cursor.split("::", 2)
            occurred_at = datetime.fromisoformat(occurred_at_raw)
            kind_order = int(kind_order_raw)
            if (
                occurred_at.tzinfo is None
                or kind_order not in _SORT_ORDER.values()
                or not item_id
            ):
                raise ValueError
        except (TypeError, ValueError) as error:
            raise ValueError(tr('api.auto.review_timeline_service.invalidActiveRecordCursor')) from error
        return occurred_at.astimezone(UTC), kind_order, item_id

    @staticmethod
    def _before_cursor_condition(
        timestamp_column,
        kind_order_column,
        item_id_column,
        cursor_key: tuple[datetime, int, str],
    ):
        cursor_time, cursor_kind_order, cursor_item_id = cursor_key
        database_time = cursor_time.astimezone(UTC).replace(tzinfo=None)
        return or_(
            timestamp_column < database_time,
            and_(
                timestamp_column == database_time,
                or_(
                    kind_order_column < cursor_kind_order,
                    and_(
                        kind_order_column == cursor_kind_order,
                        item_id_column < cursor_item_id,
                    ),
                ),
            ),
        )

    async def count_for_submission(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        snapshot_ids: Iterable[int] | None = None,
    ) -> int:
        resolved_snapshot_ids = list(snapshot_ids or ())
        if snapshot_ids is None:
            resolved_snapshot_ids = list(
                (
                    await db.scalars(
                        select(PluginSubmissionSnapshot.id).where(
                            PluginSubmissionSnapshot.submission_id == submission.id
                        )
                    )
                ).all()
            )
        total = int(
            await db.scalar(
                select(func.count())
                .select_from(PluginReviewEvent)
                .where(PluginReviewEvent.submission_id == submission.id)
            )
            or 0
        )
        if not resolved_snapshot_ids:
            return total

        job_count, started_count, failed_count = (
            await db.execute(
                select(
                    func.count(ReviewJob.id),
                    func.sum(
                        case((ReviewJob.started_at.is_not(None), 1), else_=0)
                    ),
                    func.sum(
                        case(
                            (ReviewJob.status == ReviewJobStatus.FAILED, 1),
                            else_=0,
                        )
                    ),
                ).where(ReviewJob.snapshot_id.in_(resolved_snapshot_ids))
            )
        ).one()
        total += int(job_count or 0) + int(started_count or 0) + int(failed_count or 0)
        total += int(
            await db.scalar(
                select(func.count())
                .select_from(ReviewEvidenceRun)
                .where(ReviewEvidenceRun.snapshot_id.in_(resolved_snapshot_ids))
            )
            or 0
        )
        waiver_count, revoked_count = (
            await db.execute(
                select(
                    func.count(ReviewEvidenceWaiver.id),
                    func.sum(
                        case(
                            (ReviewEvidenceWaiver.revoked_at.is_not(None), 1),
                            else_=0,
                        )
                    ),
                )
                .join(
                    ReviewEvidenceRun,
                    ReviewEvidenceRun.id == ReviewEvidenceWaiver.evidence_run_id,
                )
                .where(ReviewEvidenceRun.snapshot_id.in_(resolved_snapshot_ids))
            )
        ).one()
        total += int(waiver_count or 0) + int(revoked_count or 0)
        return total

    async def _event_items(
        self,
        db: AsyncSession,
        submission: PluginSubmission,
        *,
        limit: int,
        cursor_key: tuple[datetime, int, str] | None,
    ) -> list[ReviewTimelineItem]:
        conditions = [PluginReviewEvent.submission_id == submission.id]
        kind_order = case(
            *[
                (
                    PluginReviewEvent.event_type == event_type,
                    _SORT_ORDER[kind],
                )
                for event_type, kind in _EVENT_KINDS.items()
            ],
            else_=0,
        )
        item_id = literal("event:") + cast(PluginReviewEvent.id, String)
        if cursor_key is not None:
            conditions.append(
                self._before_cursor_condition(
                    PluginReviewEvent.created_at,
                    kind_order,
                    item_id,
                    cursor_key,
                )
            )
        events = list(
            (
                await db.scalars(
                    select(PluginReviewEvent)
                    .where(*conditions)
                    .order_by(
                        PluginReviewEvent.created_at.desc(),
                        kind_order.desc(),
                        item_id.desc(),
                    )
                    .limit(limit)
                )
            ).all()
        )
        return [self._event_item(submission, event) for event in events]

    async def _job_items(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        snapshot_ids: Iterable[int],
        include_internal_details: bool,
        limit: int,
        cursor_key: tuple[datetime, int, str] | None,
    ) -> list[ReviewTimelineItem]:
        queued_conditions = [ReviewJob.snapshot_id.in_(snapshot_ids)]
        started_conditions = [
            ReviewJob.snapshot_id.in_(snapshot_ids),
            ReviewJob.started_at.is_not(None),
        ]
        failed_conditions = [
            ReviewJob.snapshot_id.in_(snapshot_ids),
            ReviewJob.status == ReviewJobStatus.FAILED,
        ]
        queued_item_id = (
            literal("job:")
            + cast(ReviewJob.id, String)
            + literal(":queued")
        )
        started_item_id = (
            literal("job:")
            + cast(ReviewJob.id, String)
            + literal(":started")
        )
        failed_item_id = (
            literal("job:")
            + cast(ReviewJob.id, String)
            + literal(":failed")
        )
        failed_at = func.coalesce(ReviewJob.completed_at, ReviewJob.updated_at)
        if cursor_key is not None:
            queued_conditions.append(
                self._before_cursor_condition(
                    ReviewJob.created_at,
                    _SORT_ORDER[ReviewTimelineKind.CHECK_QUEUED],
                    queued_item_id,
                    cursor_key,
                )
            )
            started_conditions.append(
                self._before_cursor_condition(
                    ReviewJob.started_at,
                    _SORT_ORDER[ReviewTimelineKind.CHECK_STARTED],
                    started_item_id,
                    cursor_key,
                )
            )
            failed_conditions.append(
                self._before_cursor_condition(
                    failed_at,
                    _SORT_ORDER[ReviewTimelineKind.CHECK_FAILED],
                    failed_item_id,
                    cursor_key,
                )
            )
        queued_jobs = list(
            (
                await db.scalars(
                    select(ReviewJob)
                    .where(*queued_conditions)
                    .order_by(ReviewJob.created_at.desc(), queued_item_id.desc())
                    .limit(limit)
                )
            ).all()
        )
        started_jobs = list(
            (
                await db.scalars(
                    select(ReviewJob)
                    .where(*started_conditions)
                    .order_by(ReviewJob.started_at.desc(), started_item_id.desc())
                    .limit(limit)
                )
            ).all()
        )
        failed_jobs = list(
            (
                await db.scalars(
                    select(ReviewJob)
                    .where(*failed_conditions)
                    .order_by(failed_at.desc(), failed_item_id.desc())
                    .limit(limit)
                )
            ).all()
        )
        items = [
            ReviewTimelineItem(
                id=f"job:{job.id}:queued",
                kind=ReviewTimelineKind.CHECK_QUEUED,
                occurred_at=job.created_at,
                actor_role=self._actor_role(submission, job.requested_by),
                actor_id=job.requested_by,
                next_actor=ReviewTimelineNextActor.SYSTEM,
                submission_id=submission.id,
                snapshot_id=job.snapshot_id,
                check_id=job.check_id,
                source_id=job.id,
                metadata={"attempt_count": job.attempt_count},
            )
            for job in queued_jobs
        ]
        items.extend(
            [
                ReviewTimelineItem(
                    id=f"job:{job.id}:started",
                    kind=ReviewTimelineKind.CHECK_STARTED,
                    occurred_at=job.started_at,
                    actor_role=ReviewTimelineActor.SYSTEM,
                    next_actor=ReviewTimelineNextActor.SYSTEM,
                    submission_id=submission.id,
                    snapshot_id=job.snapshot_id,
                    check_id=job.check_id,
                    source_id=job.id,
                    metadata={"attempt_count": job.attempt_count},
                )
                for job in started_jobs
                if job.started_at is not None
            ]
        )
        items.extend(
            [
                ReviewTimelineItem(
                    id=f"job:{job.id}:failed",
                    kind=ReviewTimelineKind.CHECK_FAILED,
                    occurred_at=job.completed_at or job.updated_at,
                    actor_role=ReviewTimelineActor.SYSTEM,
                    next_actor=ReviewTimelineNextActor.REVIEWER,
                    submission_id=submission.id,
                    snapshot_id=job.snapshot_id,
                    check_id=job.check_id,
                    source_id=job.id,
                    outcome=ReviewJobStatus.FAILED.value,
                    detail=job.failure_message if include_internal_details else None,
                    metadata={"attempt_count": job.attempt_count},
                )
                for job in failed_jobs
            ]
        )
        return items

    async def _evidence_items(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        snapshot_ids: Iterable[int],
        limit: int,
        cursor_key: tuple[datetime, int, str] | None,
    ) -> list[ReviewTimelineItem]:
        conditions = [ReviewEvidenceRun.snapshot_id.in_(snapshot_ids)]
        item_id = (
            literal("evidence:")
            + cast(ReviewEvidenceRun.id, String)
            + literal(":completed")
        )
        if cursor_key is not None:
            conditions.append(
                self._before_cursor_condition(
                    ReviewEvidenceRun.completed_at,
                    _SORT_ORDER[ReviewTimelineKind.CHECK_COMPLETED],
                    item_id,
                    cursor_key,
                )
            )
        rows = (
            await db.execute(
                select(ReviewEvidenceRun, func.count(ReviewEvidenceFinding.id))
                .outerjoin(
                    ReviewEvidenceFinding,
                    ReviewEvidenceFinding.run_id == ReviewEvidenceRun.id,
                )
                .where(*conditions)
                .group_by(ReviewEvidenceRun.id)
                .order_by(
                    ReviewEvidenceRun.completed_at.desc(),
                    item_id.desc(),
                )
                .limit(limit)
            )
        ).all()
        return [
            ReviewTimelineItem(
                id=f"evidence:{run.id}:completed",
                kind=ReviewTimelineKind.CHECK_COMPLETED,
                occurred_at=run.completed_at,
                actor_role=ReviewTimelineActor.SYSTEM,
                next_actor=self._next_actor_for_evidence(
                    run.status,
                    reviewer_assigned=bool(
                        submission.current_review_case
                        and submission.current_review_case.opened_by
                    ),
                ),
                submission_id=submission.id,
                snapshot_id=run.snapshot_id,
                check_id=run.check_id,
                source_id=run.id,
                outcome=run.status.value,
                finding_count=finding_count,
                metadata={
                    "source": run.source.value,
                    "provider": run.provider,
                },
            )
            for run, finding_count in rows
        ]

    async def _waiver_items(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        snapshot_ids: Iterable[int],
        limit: int,
        cursor_key: tuple[datetime, int, str] | None,
    ) -> list[ReviewTimelineItem]:
        created_conditions = [ReviewEvidenceRun.snapshot_id.in_(snapshot_ids)]
        revoked_conditions = [
            ReviewEvidenceRun.snapshot_id.in_(snapshot_ids),
            ReviewEvidenceWaiver.revoked_at.is_not(None),
        ]
        created_item_id = (
            literal("waiver:")
            + cast(ReviewEvidenceWaiver.id, String)
            + literal(":created")
        )
        revoked_item_id = (
            literal("waiver:")
            + cast(ReviewEvidenceWaiver.id, String)
            + literal(":revoked")
        )
        if cursor_key is not None:
            created_conditions.append(
                self._before_cursor_condition(
                    ReviewEvidenceWaiver.created_at,
                    _SORT_ORDER[ReviewTimelineKind.WAIVER_CREATED],
                    created_item_id,
                    cursor_key,
                )
            )
            revoked_conditions.append(
                self._before_cursor_condition(
                    ReviewEvidenceWaiver.revoked_at,
                    _SORT_ORDER[ReviewTimelineKind.WAIVER_REVOKED],
                    revoked_item_id,
                    cursor_key,
                )
            )
        created_rows = (
            await db.execute(
                select(ReviewEvidenceWaiver, ReviewEvidenceRun)
                .join(
                    ReviewEvidenceRun,
                    ReviewEvidenceRun.id == ReviewEvidenceWaiver.evidence_run_id,
                )
                .where(*created_conditions)
                .order_by(
                    ReviewEvidenceWaiver.created_at.desc(),
                    created_item_id.desc(),
                )
                .limit(limit)
            )
        ).all()
        revoked_rows = (
            await db.execute(
                select(ReviewEvidenceWaiver, ReviewEvidenceRun)
                .join(
                    ReviewEvidenceRun,
                    ReviewEvidenceRun.id == ReviewEvidenceWaiver.evidence_run_id,
                )
                .where(*revoked_conditions)
                .order_by(
                    ReviewEvidenceWaiver.revoked_at.desc(),
                    revoked_item_id.desc(),
                )
                .limit(limit)
            )
        ).all()
        items = [
            ReviewTimelineItem(
                id=f"waiver:{waiver.id}:created",
                kind=ReviewTimelineKind.WAIVER_CREATED,
                occurred_at=waiver.created_at,
                actor_role=self._actor_role(submission, waiver.actor_id),
                actor_id=waiver.actor_id,
                next_actor=ReviewTimelineNextActor.REVIEWER,
                submission_id=submission.id,
                snapshot_id=run.snapshot_id,
                check_id=run.check_id,
                source_id=waiver.id,
                metadata={
                    "evidence_run_id": waiver.evidence_run_id,
                    "reason": waiver.reason,
                },
            )
            for waiver, run in created_rows
        ]
        items.extend(
            [
                ReviewTimelineItem(
                    id=f"waiver:{waiver.id}:revoked",
                    kind=ReviewTimelineKind.WAIVER_REVOKED,
                    occurred_at=waiver.revoked_at,
                    actor_role=self._actor_role(
                        submission,
                        waiver.revoked_by,
                    ),
                    actor_id=waiver.revoked_by,
                    next_actor=ReviewTimelineNextActor.AUTHOR,
                    submission_id=submission.id,
                    snapshot_id=run.snapshot_id,
                    check_id=run.check_id,
                    source_id=waiver.id,
                    metadata={"evidence_run_id": waiver.evidence_run_id},
                )
                for waiver, run in revoked_rows
                if waiver.revoked_at is not None
            ]
        )
        return items

    @staticmethod
    def _event_item(
        submission: PluginSubmission,
        event: PluginReviewEvent,
    ) -> ReviewTimelineItem:
        metadata: dict[str, Any] = dict(event.payload or {})
        snapshot_id = metadata.get("snapshot_id")
        next_actor = _NEXT_ACTOR_BY_EVENT.get(event.event_type)
        if event.event_type in {
            ReviewEventType.COMMENTED,
            ReviewEventType.COMMENT_UPDATED,
            ReviewEventType.COMMENT_REOPENED,
        }:
            severity = metadata.get("severity")
            if severity in {"critical", "major"}:
                next_actor = ReviewTimelineNextActor.AUTHOR
            elif severity in {"minor", "nitpick"}:
                next_actor = ReviewTimelineNextActor.REVIEWER
            else:
                next_actor = None
        return ReviewTimelineItem(
            id=f"event:{event.id}",
            kind=_EVENT_KINDS[event.event_type],
            occurred_at=event.created_at,
            actor_role=ReviewTimelineService._actor_role(
                submission,
                event.actor_id,
            ),
            actor_id=event.actor_id,
            next_actor=next_actor,
            submission_id=submission.id,
            snapshot_id=snapshot_id if isinstance(snapshot_id, int) else None,
            case_id=event.case_id,
            source_id=event.id,
            metadata=metadata,
        )

    @staticmethod
    def _actor_role(
        submission: PluginSubmission,
        actor_id: int | None,
    ) -> ReviewTimelineActor:
        if actor_id is None:
            return ReviewTimelineActor.SYSTEM
        if actor_id == submission.author_id:
            return ReviewTimelineActor.AUTHOR
        return ReviewTimelineActor.REVIEWER

    @staticmethod
    def _next_actor_for_evidence(
        status: ReviewEvidenceStatus,
        *,
        reviewer_assigned: bool,
    ) -> ReviewTimelineNextActor | None:
        if status == ReviewEvidenceStatus.FAILED:
            return ReviewTimelineNextActor.AUTHOR
        if reviewer_assigned:
            return ReviewTimelineNextActor.REVIEWER
        return None


review_timeline_service = ReviewTimelineService()
