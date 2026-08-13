"""Resolve authoritative identity and public profile data for ``/auth/me``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import EmailStr, TypeAdapter, ValidationError

from app.core.config import settings
from app.services.personalization_projection_client import (
    AUTH_USER_STATES,
    ProjectionSourceUnavailable,
    query_projection,
)


AuthUserState = Literal["active", "deletion_scheduled", "disabled", "deleted"]
Source = Literal["auth", "community"]
_EMAIL_ADAPTER = TypeAdapter(EmailStr)


PersonalizationSourceUnavailable = ProjectionSourceUnavailable


class AuthUserNotActive(RuntimeError):
    def __init__(self, state: AuthUserState) -> None:
        self.state = state
        super().__init__(f"Auth User is {state}")


@dataclass(frozen=True, slots=True)
class CurrentUserProfile:
    username: str | None
    email: str | None
    email_verified: bool
    display_name: str | None
    avatar_url: str | None
    bio: str | None


async def _auth_projection(
    auth_user_id: str,
    fields: tuple[str, ...],
) -> dict[str, Any]:
    values = await query_projection(
        source="auth",
        url=f"{settings.AUTH_DOMAIN_SERVICE_URL.rstrip('/')}/internal/identity/query",
        header="x-auth-domain-token",
        token=settings.AUTH_DOMAIN_MARKET_TOKEN,
        identities=[auth_user_id],
        identity_field="users",
        collection="users",
        fields=fields,
    )
    value = values.get(auth_user_id)
    if value is None:
        raise PersonalizationSourceUnavailable("auth")
    state = value.get("state")
    if state not in AUTH_USER_STATES:
        raise PersonalizationSourceUnavailable("auth")
    return value


def _optional_string(value: Any, *, source: Source) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PersonalizationSourceUnavailable(source)
    return value


def _optional_email(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(_EMAIL_ADAPTER.validate_python(value))
    except ValidationError as exc:
        raise PersonalizationSourceUnavailable("auth") from exc


async def resolve_current_user_profile(auth_user_id: str) -> CurrentUserProfile:
    """Resolve one linked user without relying on stale Market snapshots.

    Auth permits at most three selected fields, so identity data is fetched in
    two projections. Requiring the lifecycle state to match across both calls
    prevents combining values observed on opposite sides of a state change.
    """

    identity, contact = await _resolve_auth_parts(auth_user_id)
    state = identity["state"]
    if state != contact["state"]:
        raise PersonalizationSourceUnavailable("auth")
    if state in {"disabled", "deleted"}:
        raise AuthUserNotActive(state)

    username = _optional_string(identity.get("username"), source="auth")
    email = _optional_email(contact.get("email"))
    email_verified = contact.get("email_verified")
    if not isinstance(email_verified, bool):
        raise PersonalizationSourceUnavailable("auth")

    profile = None
    if settings.community_profile_enabled:
        profiles = await query_projection(
            source="community",
            url=(
                f"{settings.COMMUNITY_SERVICE_URL.rstrip('/')}"
                "/api/v1/profile-directory/query"
            ),
            header="x-profile-directory-token",
            token=settings.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN,
            identities=[auth_user_id],
            identity_field="auth_user_ids",
            collection="profiles",
            fields=("display_name", "avatar_url", "bio"),
        )
        profile = profiles.get(auth_user_id)
    if profile is None:
        profile = {"display_name": None, "avatar_url": None, "bio": None}

    return CurrentUserProfile(
        username=username,
        email=email,
        email_verified=email_verified,
        display_name=_optional_string(profile.get("display_name"), source="community"),
        avatar_url=_optional_string(profile.get("avatar_url"), source="community"),
        bio=_optional_string(profile.get("bio"), source="community"),
    )


async def _resolve_auth_parts(
    auth_user_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    identity = await _auth_projection(auth_user_id, ("state", "username"))
    contact = await _auth_projection(
        auth_user_id,
        ("state", "email", "email_verified"),
    )
    return identity, contact
