"""Batch public author projection for plugin responses."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.i18n import tr
from app.models.plugin import Plugin
from app.models.user import User
from app.schemas.plugin import PluginAuthor
from app.services.personalization_projection_client import (
    ProjectionSource,
    ProjectionSourceUnavailable,
    public_projection_cache_ttl,
    query_projection,
)


_AUTH_FIELDS = ("state", "username")
_COMMUNITY_FIELDS = ("display_name", "avatar_url")


@dataclass(frozen=True, slots=True)
class PublicAuthorResolution:
    author: PluginAuthor
    suppress_profile: bool
    linked: bool
    bio: str | None


async def resolve_public_authors(
    db: AsyncSession,
    author_ids: Sequence[int],
    *,
    include_bio: bool = False,
) -> dict[int, PublicAuthorResolution]:
    """Resolve distinct Market author IDs to safe public identity fields."""
    distinct_author_ids = sorted(set(author_ids))
    if not distinct_author_ids:
        return {}
    authors = list(
        (
            await db.execute(
                select(User).where(
                    User.id.in_(distinct_author_ids),
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    linked_ids = list(
        dict.fromkeys(
            author.auth_user_id
            for author in authors
            if _is_auth_user_id(author.auth_user_id)
        )
    )
    community_fields = (
        (*_COMMUNITY_FIELDS, "bio") if include_bio else _COMMUNITY_FIELDS
    )
    auth_profiles, community_profiles = await _resolve_sources(
        linked_ids,
        community_fields=community_fields,
    )
    unknown_author = tr("api.public.unknown_author")
    resolved: dict[int, PublicAuthorResolution] = {}

    for author in authors:
        auth_user_id = author.auth_user_id
        auth_profile = (
            auth_profiles.get(auth_user_id)
            if auth_profiles is not None and auth_user_id
            else None
        )
        community_profile = (
            community_profiles.get(auth_user_id)
            if community_profiles is not None and auth_user_id
            else None
        )
        local_username = _public_text(author.username)
        local_display_name = _public_text(author.display_name)
        linked_author = _is_auth_user_id(auth_user_id)
        auth_user_exists = (
            not linked_author or auth_profiles is None or auth_profile is not None
        )
        auth_user_authoritatively_missing = (
            linked_author and auth_profiles is not None and auth_profile is None
        )
        auth_user_inactive = auth_profile is not None and auth_profile.get("state") in {
            "disabled",
            "deleted",
        }
        if not auth_user_exists or auth_user_inactive:
            username = unknown_author
            display_name = None
            avatar_url = None
            bio = None
        else:
            canonical_username = (
                _public_text(auth_profile.get("username"))
                if auth_profile is not None
                else None
            )
            username = canonical_username or (
                local_username
                if not linked_author or auth_profiles is None
                else unknown_author
            ) or unknown_author
            if auth_profiles is not None and community_profile is not None:
                display_name = _public_text(community_profile.get("display_name"))
                avatar_url = community_profile.get("avatar_url")
                if not isinstance(avatar_url, str):
                    avatar_url = None
                bio = _public_text(community_profile.get("bio")) if include_bio else None
            elif linked_author:
                display_name = None
                avatar_url = None
                bio = None
            else:
                display_name = local_display_name
                avatar_url = author.avatar_url
                bio = _public_text(author.bio) if include_bio else None

        resolved[author.id] = PublicAuthorResolution(
            author=PluginAuthor(
                id=author.id,
                username=username,
                display_name=display_name,
                avatar_url=avatar_url,
            ),
            suppress_profile=auth_user_inactive or auth_user_authoritatively_missing,
            linked=linked_author,
            bio=bio,
        )
    return resolved


def _public_text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    try:
        uuid.UUID(candidate)
    except ValueError:
        return candidate
    return None


def _is_auth_user_id(value: object) -> bool:
    if not isinstance(value, str) or value != value.lower():
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return str(parsed) == value and parsed.version in range(1, 9)


async def _post_projection(
    *,
    source: ProjectionSource,
    url: str,
    header: str,
    token: str,
    identity_field: str,
    requested: list[str],
    collection: str,
    fields: tuple[str, ...],
    cache_ttl_seconds: float = 0,
) -> dict[str, dict[str, Any]] | None:
    try:
        return await query_projection(
            source=source,
            url=url,
            header=header,
            token=token,
            identities=requested,
            identity_field=identity_field,
            collection=collection,
            fields=fields,
            cache_ttl_seconds=cache_ttl_seconds,
        )
    except ProjectionSourceUnavailable:
        return None


async def _resolve_sources(
    auth_user_ids: list[str],
    *,
    community_fields: tuple[str, ...],
) -> tuple[dict[str, dict[str, Any]] | None, dict[str, dict[str, Any]] | None]:
    if not auth_user_ids:
        return {}, {}
    auth_request = _post_projection(
        source="auth",
        url=f"{settings.AUTH_DOMAIN_SERVICE_URL.rstrip('/')}/internal/identity/query",
        header="x-auth-domain-token",
        token=settings.AUTH_DOMAIN_MARKET_TOKEN,
        identity_field="users",
        requested=auth_user_ids,
        collection="users",
        fields=_AUTH_FIELDS,
    )
    community_request = (
        _post_projection(
            source="community",
            url=(
                f"{settings.COMMUNITY_SERVICE_URL.rstrip('/')}"
                "/api/v1/profile-directory/query"
            ),
            header="x-profile-directory-token",
            token=settings.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN,
            identity_field="auth_user_ids",
            requested=auth_user_ids,
            collection="profiles",
            fields=community_fields,
            cache_ttl_seconds=public_projection_cache_ttl(),
        )
        if settings.community_profile_enabled
        else asyncio.sleep(0, result=None)
    )
    return await asyncio.gather(auth_request, community_request)


async def attach_public_authors(db: AsyncSession, plugins: Sequence[Plugin]) -> None:
    """Attach one authoritative public-author projection per distinct page author."""
    if not plugins:
        return
    projected_authors = await resolve_public_authors(
        db, [plugin.author_id for plugin in plugins]
    )
    unknown_author = tr("api.public.unknown_author")

    for plugin in plugins:
        resolution = projected_authors.get(plugin.author_id)
        projected = (
            resolution.author
            if resolution is not None
            else PluginAuthor(
                id=plugin.author_id,
                username=unknown_author,
                display_name=None,
                avatar_url=None,
            )
        )
        plugin.__dict__["projected_author"] = projected
        plugin.__dict__["projected_author_name"] = (
            projected.display_name or projected.username
        )
