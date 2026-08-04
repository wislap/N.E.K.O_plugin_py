from __future__ import annotations

from collections import defaultdict, deque

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceStatus,
)
from app.schemas.review_finding_diff import (
    ReviewFindingCheckDiff,
    ReviewFindingComparison,
    ReviewFindingDiff,
    ReviewFindingDiffItem,
)
from app.services.review_evidence_service import (
    ReviewEvidenceService,
    review_evidence_service,
)


class ReviewFindingDiffService:
    def __init__(
        self,
        *,
        evidence_service: ReviewEvidenceService = review_evidence_service,
    ) -> None:
        self.evidence_service = evidence_service

    async def compare(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        snapshot_id: int,
    ) -> ReviewFindingDiff | None:
        current_result = await db.execute(
            select(PluginSubmissionSnapshot).where(
                PluginSubmissionSnapshot.id == snapshot_id,
                PluginSubmissionSnapshot.submission_id == submission_id,
            )
        )
        current = current_result.scalar_one_or_none()
        if current is None:
            return None

        previous_result = await db.execute(
            select(PluginSubmissionSnapshot)
            .where(
                PluginSubmissionSnapshot.submission_id == submission_id,
                PluginSubmissionSnapshot.revision_number < current.revision_number,
            )
            .order_by(
                PluginSubmissionSnapshot.revision_number.desc(),
                PluginSubmissionSnapshot.id.desc(),
            )
            .limit(1)
        )
        previous = previous_result.scalar_one_or_none()
        current_source_id, _, current_runs = (
            await self.evidence_service.list_for_target(db, current)
        )
        previous_source_id = None
        previous_runs = []
        if previous is not None:
            previous_source_id, _, previous_runs = (
                await self.evidence_service.list_for_target(db, previous)
            )
        latest: dict[tuple[int, str], ReviewEvidenceRun] = {}
        for run in [*current_runs, *previous_runs]:
            latest.setdefault((run.snapshot_id, run.check_id), run)

        check_ids = sorted(
            {
                run.check_id for run in [*current_runs, *previous_runs]
            }
        )
        checks = [
            self._compare_check(
                check_id=check_id,
                current_snapshot=current,
                previous_snapshot=previous,
                current_run=latest.get((current_source_id, check_id)),
                previous_run=(
                    latest.get((previous_source_id, check_id))
                    if previous_source_id is not None
                    else None
                ),
            )
            for check_id in check_ids
        ]
        return ReviewFindingDiff(
            submission_id=submission_id,
            current_snapshot_id=current.id,
            current_revision_number=current.revision_number,
            previous_snapshot_id=previous.id if previous is not None else None,
            previous_revision_number=(
                previous.revision_number if previous is not None else None
            ),
            checks=checks,
        )

    def _compare_check(
        self,
        *,
        check_id: str,
        current_snapshot: PluginSubmissionSnapshot,
        previous_snapshot: PluginSubmissionSnapshot | None,
        current_run: ReviewEvidenceRun | None,
        previous_run: ReviewEvidenceRun | None,
    ) -> ReviewFindingCheckDiff:
        current_valid = self._valid_run(current_run, current_snapshot)
        previous_valid = (
            self._valid_run(previous_run, previous_snapshot)
            if previous_snapshot is not None
            else False
        )
        current_findings = list(current_run.findings) if current_valid and current_run else []
        previous_findings = (
            list(previous_run.findings) if previous_valid and previous_run else []
        )
        base = {
            "check_id": check_id,
            "current_run_id": current_run.id if current_run else None,
            "previous_run_id": previous_run.id if previous_run else None,
            "config_changed": bool(
                current_valid
                and previous_valid
                and current_run
                and previous_run
                and current_run.config_version != previous_run.config_version
            ),
        }
        if not current_valid:
            return ReviewFindingCheckDiff(
                **base,
                comparison=ReviewFindingComparison.CURRENT_UNAVAILABLE,
            )
        if previous_snapshot is None:
            return ReviewFindingCheckDiff(
                **base,
                comparison=ReviewFindingComparison.FIRST_REVISION,
                current_findings=self._items(current_findings),
            )
        if not previous_valid:
            return ReviewFindingCheckDiff(
                **base,
                comparison=ReviewFindingComparison.BASELINE_UNAVAILABLE,
                current_findings=self._items(current_findings),
            )

        persistent_current_ids, resolved, new = self._match(
            previous_findings,
            current_findings,
        )
        return ReviewFindingCheckDiff(
            **base,
            comparison=ReviewFindingComparison.COMPARABLE,
            new_findings=self._items(new),
            persistent_findings=self._items(
                [finding for finding in current_findings if finding.id in persistent_current_ids]
            ),
            resolved_findings=self._items(resolved),
            current_findings=self._items(current_findings),
        )

    @staticmethod
    def _valid_run(
        run: ReviewEvidenceRun | None,
        snapshot: PluginSubmissionSnapshot | None,
    ) -> bool:
        return bool(
            run
            and snapshot
            and run.status != ReviewEvidenceStatus.ERROR
            and snapshot.resolved_commit
            and run.commit_sha.lower() == snapshot.resolved_commit.lower()
        )

    def _match(
        self,
        previous: list[ReviewEvidenceFinding],
        current: list[ReviewEvidenceFinding],
    ) -> tuple[set[int], list[ReviewEvidenceFinding], list[ReviewEvidenceFinding]]:
        unmatched_previous = list(previous)
        unmatched_current = list(current)
        persistent_current_ids: set[int] = set()
        for key in (self._fingerprint_key, self._semantic_key):
            previous_buckets: dict[tuple[str, ...], deque[ReviewEvidenceFinding]] = defaultdict(deque)
            for finding in sorted(unmatched_previous, key=self._sort_key):
                match_key = key(finding)
                if match_key is not None:
                    previous_buckets[match_key].append(finding)
            matched_previous_ids: set[int] = set()
            matched_current_ids: set[int] = set()
            for finding in sorted(unmatched_current, key=self._sort_key):
                match_key = key(finding)
                if match_key is None or not previous_buckets[match_key]:
                    continue
                matched_previous = previous_buckets[match_key].popleft()
                matched_previous_ids.add(matched_previous.id)
                matched_current_ids.add(finding.id)
                persistent_current_ids.add(finding.id)
            unmatched_previous = [
                finding for finding in unmatched_previous
                if finding.id not in matched_previous_ids
            ]
            unmatched_current = [
                finding for finding in unmatched_current
                if finding.id not in matched_current_ids
            ]
        return persistent_current_ids, unmatched_previous, unmatched_current

    @staticmethod
    def _fingerprint_key(
        finding: ReviewEvidenceFinding,
    ) -> tuple[str, ...] | None:
        fingerprint = (finding.fingerprint or "").strip()
        if not fingerprint:
            return None
        return (finding.tool.strip().lower(), fingerprint)

    @staticmethod
    def _semantic_key(finding: ReviewEvidenceFinding) -> tuple[str, ...]:
        path = (finding.target_path or "").replace("\\", "/").strip().lower()
        message = " ".join(finding.message.split()).lower()
        return (
            finding.tool.strip().lower(),
            (finding.rule_id or "").strip().lower(),
            path,
            message,
        )

    @staticmethod
    def _sort_key(finding: ReviewEvidenceFinding) -> tuple[int, int]:
        return finding.start_line or 0, finding.id

    @staticmethod
    def _items(
        findings: list[ReviewEvidenceFinding],
    ) -> list[ReviewFindingDiffItem]:
        return [ReviewFindingDiffItem.model_validate(finding) for finding in findings]


review_finding_diff_service = ReviewFindingDiffService()
