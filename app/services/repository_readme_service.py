"""Read public plugin READMEs from an immutable, reviewed repository source."""

from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
from dataclasses import dataclass
import logging
import re
from typing import Literal

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.plugin import Plugin
from app.models.plugin_submission import (
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewDecision,
)
from app.models.version import Version
from app.services.github_read_router import (
    GitHubReadRouter,
    GitHubReadUnavailable,
    github_read_router,
)
from app.services.transactions import end_read_transaction_before_io
from app.utils.plugin_validator import parse_github_repository


logger = logging.getLogger(__name__)

MAX_REPOSITORY_README_BYTES = 256 * 1024
_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
ReadmeAvailability = Literal["available", "missing", "temporarily_unavailable"]


@dataclass(frozen=True)
class RepositoryReadmeResult:
    availability: ReadmeAvailability
    content: str
    repository_url: str | None
    source_ref: str | None


@dataclass(frozen=True)
class _RepositoryReadmeSource:
    repository_url: str | None
    source_ref: str | None
    stored_content: str | None


class RepositoryReadmeService:
    """Bounded, single-flight reader for immutable GitHub README content."""

    def __init__(
        self,
        *,
        router: GitHubReadRouter | None = None,
        max_cache_entries: int = 256,
    ) -> None:
        if max_cache_entries < 1:
            raise ValueError("README cache size must be positive")
        self._router = router or github_read_router
        self._max_cache_entries = max_cache_entries
        self._cache: OrderedDict[tuple[str, str], RepositoryReadmeResult] = OrderedDict()
        self._inflight: dict[
            tuple[str, str], asyncio.Task[RepositoryReadmeResult]
        ] = {}

    async def get_for_public_plugin(
        self,
        db: AsyncSession,
        plugin: Plugin,
    ) -> RepositoryReadmeResult:
        source = await _resolve_readme_source(db, plugin)
        await end_read_transaction_before_io(db)

        if not source.repository_url or not source.source_ref:
            return RepositoryReadmeResult(
                availability="available" if source.stored_content else "missing",
                content=source.stored_content or "",
                repository_url=source.repository_url,
                source_ref=None,
            )

        try:
            repository = parse_github_repository(source.repository_url)
        except ValueError as error:
            logger.warning(
                "repository_readme.invalid_repository repository=%s error=%s",
                source.repository_url,
                type(error).__name__,
            )
            return RepositoryReadmeResult(
                availability="temporarily_unavailable",
                content="",
                repository_url=None,
                source_ref=source.source_ref,
            )
        canonical_url = f"https://github.com/{repository.owner}/{repository.repository}"
        cache_key = (canonical_url.casefold(), source.source_ref.lower())
        cached = self._cache.get(cache_key)
        if cached is not None:
            self._cache.move_to_end(cache_key)
            return cached

        task = self._inflight.get(cache_key)
        if task is None:
            task = asyncio.create_task(
                self._fetch_cache_and_release(
                    cache_key,
                    canonical_url,
                    source.source_ref,
                ),
            )
            self._inflight[cache_key] = task
        return await asyncio.shield(task)

    async def _fetch_cache_and_release(
        self,
        cache_key: tuple[str, str],
        repository_url: str,
        source_ref: str,
    ) -> RepositoryReadmeResult:
        try:
            result = await self._fetch(repository_url, source_ref)
            if result.availability != "temporarily_unavailable":
                self._remember(cache_key, result)
            return result
        finally:
            current_task = asyncio.current_task()
            if self._inflight.get(cache_key) is current_task:
                self._inflight.pop(cache_key, None)

    def _remember(
        self,
        cache_key: tuple[str, str],
        result: RepositoryReadmeResult,
    ) -> None:
        self._cache[cache_key] = result
        self._cache.move_to_end(cache_key)
        while len(self._cache) > self._max_cache_entries:
            self._cache.popitem(last=False)

    async def _fetch(
        self,
        repository_url: str,
        source_ref: str,
    ) -> RepositoryReadmeResult:
        repository = parse_github_repository(repository_url)
        try:
            response = await self._router.get(
                f"/repos/{repository.owner}/{repository.repository}/readme",
                headers=_github_headers(),
                params={"ref": source_ref},
                expected_json_type=dict,
            )
            if response.status_code == 404:
                return RepositoryReadmeResult(
                    availability="missing",
                    content="",
                    repository_url=repository_url,
                    source_ref=source_ref,
                )
            response.raise_for_status()
            content = _decode_readme(response.json())
            return RepositoryReadmeResult(
                availability="available" if content else "missing",
                content=content,
                repository_url=repository_url,
                source_ref=source_ref,
            )
        except (
            GitHubReadUnavailable,
            httpx.HTTPError,
            UnicodeDecodeError,
            ValueError,
        ) as error:
            logger.warning(
                "repository_readme.fetch_failed repository=%s ref=%s error=%s",
                repository_url,
                source_ref,
                type(error).__name__,
            )
            return RepositoryReadmeResult(
                availability="temporarily_unavailable",
                content="",
                repository_url=repository_url,
                source_ref=source_ref,
            )


async def _resolve_readme_source(
    db: AsyncSession,
    plugin: Plugin,
) -> _RepositoryReadmeSource:
    approved_snapshot = (
        await db.execute(
            select(
                PluginSubmissionSnapshot.repo_url,
                PluginSubmissionSnapshot.resolved_commit,
            )
            .join(
                PluginSubmission,
                PluginSubmission.current_snapshot_id == PluginSubmissionSnapshot.id,
            )
            .where(
                PluginSubmission.plugin_id == plugin.id,
                PluginSubmission.decision == ReviewDecision.APPROVED,
            )
            .order_by(
                PluginSubmission.closed_at.desc(),
                PluginSubmission.id.desc(),
            )
            .limit(1)
        )
    ).one_or_none()
    if approved_snapshot and _is_commit(approved_snapshot.resolved_commit):
        return _RepositoryReadmeSource(
            repository_url=approved_snapshot.repo_url,
            source_ref=approved_snapshot.resolved_commit.lower(),
            stored_content=None,
        )

    published_source = (
        await db.execute(
            select(Version.source_repo_url, Version.source_commit)
            .where(
                Version.plugin_id == plugin.id,
                Version.source_commit.is_not(None),
            )
            .order_by(
                Version.is_latest.desc(),
                Version.created_at.desc(),
                Version.id.desc(),
            )
        )
    ).first()
    if published_source and _is_commit(published_source.source_commit):
        return _RepositoryReadmeSource(
            repository_url=published_source.source_repo_url or plugin.repo_url,
            source_ref=published_source.source_commit.lower(),
            stored_content=None,
        )

    return _RepositoryReadmeSource(
        repository_url=plugin.repo_url,
        source_ref=None,
        stored_content=plugin.readme,
    )


def _is_commit(value: str | None) -> bool:
    return bool(value and _SHA40_RE.fullmatch(value))


def _decode_readme(payload: dict) -> str:
    encoded = payload.get("content")
    if payload.get("encoding") not in (None, "base64") or not isinstance(encoded, str):
        raise ValueError("GitHub README payload has no content")
    compact = "".join(encoded.split())
    decoded = base64.b64decode(compact, validate=True)
    if len(decoded) > MAX_REPOSITORY_README_BYTES:
        raise ValueError("GitHub README exceeds the public size limit")
    return decoded.decode("utf-8")


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"
    return headers


repository_readme_service = RepositoryReadmeService()


__all__ = [
    "MAX_REPOSITORY_README_BYTES",
    "RepositoryReadmeResult",
    "RepositoryReadmeService",
    "repository_readme_service",
]
