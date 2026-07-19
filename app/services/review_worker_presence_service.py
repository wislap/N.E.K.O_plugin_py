from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.review_worker import ReviewWorkerInstance


WORKER_PRESENCE_RETENTION = timedelta(days=30)


class ReviewWorkerIncarnationLost(RuntimeError):
    pass


class ReviewWorkerPresenceService:
    """Maintain one replaceable presence row per stable worker identity."""

    async def register(
        self,
        database: AsyncSession,
        *,
        worker_id: str,
        now: datetime,
    ) -> ReviewWorkerInstance:
        normalized_id = self._worker_id(worker_id)
        timestamp = self._database_time(now)
        await database.execute(
            delete(ReviewWorkerInstance).where(
                ReviewWorkerInstance.worker_id != normalized_id,
                ReviewWorkerInstance.last_seen_at
                < timestamp - WORKER_PRESENCE_RETENTION,
            )
        )
        worker = await database.get(ReviewWorkerInstance, normalized_id)
        incarnation_id = uuid4().hex
        if worker is None:
            worker = ReviewWorkerInstance(
                worker_id=normalized_id,
                incarnation_id=incarnation_id,
                started_at=timestamp,
                last_seen_at=timestamp,
            )
            database.add(worker)
        else:
            worker.incarnation_id = incarnation_id
            worker.started_at = timestamp
            worker.last_seen_at = timestamp
            worker.stopped_at = None
            worker.current_job_id = None
        await database.commit()
        return worker

    async def heartbeat(
        self,
        database: AsyncSession,
        *,
        worker_id: str,
        incarnation_id: str,
        current_job_id: int | None,
        now: datetime,
    ) -> ReviewWorkerInstance:
        normalized_id = self._worker_id(worker_id)
        timestamp = self._database_time(now)
        result = await database.execute(
            update(ReviewWorkerInstance)
            .where(
                ReviewWorkerInstance.worker_id == normalized_id,
                ReviewWorkerInstance.incarnation_id
                == self._incarnation_id(incarnation_id),
            )
            .values(
                last_seen_at=timestamp,
                stopped_at=None,
                current_job_id=current_job_id,
            )
        )
        if result.rowcount != 1:
            await database.rollback()
            raise ReviewWorkerIncarnationLost(
                "review worker incarnation is no longer current"
            )
        await database.commit()
        worker = await database.get(ReviewWorkerInstance, normalized_id)
        assert worker is not None
        return worker

    async def mark_offline(
        self,
        database: AsyncSession,
        *,
        worker_id: str,
        incarnation_id: str,
        now: datetime,
    ) -> ReviewWorkerInstance | None:
        normalized_id = self._worker_id(worker_id)
        timestamp = self._database_time(now)
        result = await database.execute(
            update(ReviewWorkerInstance)
            .where(
                ReviewWorkerInstance.worker_id == normalized_id,
                ReviewWorkerInstance.incarnation_id
                == self._incarnation_id(incarnation_id),
            )
            .values(
                last_seen_at=timestamp,
                stopped_at=timestamp,
                current_job_id=None,
            )
        )
        if result.rowcount != 1:
            await database.rollback()
            return None
        await database.commit()
        worker = await database.get(ReviewWorkerInstance, normalized_id)
        assert worker is not None
        return worker

    @staticmethod
    def _worker_id(worker_id: str) -> str:
        normalized = worker_id.strip()
        if not normalized or len(normalized) > 120:
            raise ValueError("review worker id is missing or too long")
        return normalized

    @staticmethod
    def _database_time(value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("review worker timestamps must include a timezone")
        return value.astimezone(UTC).replace(tzinfo=None)

    @staticmethod
    def _incarnation_id(incarnation_id: str) -> str:
        normalized = incarnation_id.strip()
        if not normalized or len(normalized) > 64:
            raise ValueError("review worker incarnation id is missing or too long")
        return normalized


review_worker_presence_service = ReviewWorkerPresenceService()
