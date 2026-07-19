"""Resolve authoritative identity and public profile data for ``/auth/me``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import EmailStr, TypeAdapter, ValidationError

from app.core.config import settings


AuthUserState = Literal["active", "deletion_scheduled", "disabled", "deleted"]
Source = Literal["auth", "community"]
_EMAIL_ADAPTER = TypeAdapter(EmailStr)


class PersonalizationSourceUnavailable(RuntimeError):
    def __init__(self, source: Source) -> None:
        self.source = source
        super().__init__(f"{source} personalization source is unavailable")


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


async def _post_json(
    *,
    client: httpx.AsyncClient,
    url: str,
    body: dict[str, Any],
    header: str,
    token: str,
    source: Source,
) -> dict[str, Any]:
    try:
        response = await client.post(
            url,
            json=body,
            headers={header: token, "accept": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("response must be an object")
        return payload
    except (httpx.HTTPError, TypeError, ValueError) as exc:
        raise PersonalizationSourceUnavailable(source) from exc


def _single_projection(
    payload: dict[str, Any],
    *,
    auth_user_id: str,
    fields: tuple[str, ...],
    source: Source,
    collection: str,
) -> dict[str, Any] | None:
    try:
        values = payload[collection]
        missing = payload["missing"]
        if not isinstance(values, dict) or not isinstance(missing, list):
            raise ValueError("invalid response collection")
        if set(values) | set(missing) != {auth_user_id} or set(values) & set(missing):
            raise ValueError("response does not partition the request")
        if len(missing) != len(set(missing)):
            raise ValueError("duplicate missing identity")
        if auth_user_id in missing:
            return None
        value = values[auth_user_id]
        if not isinstance(value, dict) or set(value) != set(fields):
            raise ValueError("projection is incomplete")
        return value
    except (KeyError, TypeError, ValueError) as exc:
        raise PersonalizationSourceUnavailable(source) from exc


async def _auth_projection(
    client: httpx.AsyncClient,
    auth_user_id: str,
    fields: tuple[str, ...],
) -> dict[str, Any]:
    payload = await _post_json(
        client=client,
        url=f"{settings.AUTH_DOMAIN_SERVICE_URL.rstrip('/')}/internal/identity/query",
        body={"users": [auth_user_id], "fields": list(fields)},
        header="x-auth-domain-token",
        token=settings.AUTH_DOMAIN_MARKET_TOKEN,
        source="auth",
    )
    value = _single_projection(
        payload,
        auth_user_id=auth_user_id,
        fields=fields,
        source="auth",
        collection="users",
    )
    if value is None:
        raise PersonalizationSourceUnavailable("auth")
    state = value.get("state")
    if state not in {"active", "deletion_scheduled", "disabled", "deleted"}:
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

    async with httpx.AsyncClient(timeout=settings.PERSONALIZATION_TIMEOUT_SECONDS) as client:
        identity, contact = await _resolve_auth_parts(client, auth_user_id)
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
            profile_payload = await _post_json(
                client=client,
                url=f"{settings.COMMUNITY_SERVICE_URL.rstrip('/')}/api/v1/profile-directory/query",
                body={
                    "auth_user_ids": [auth_user_id],
                    "fields": ["display_name", "avatar_url", "bio"],
                },
                header="x-profile-directory-token",
                token=settings.PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN,
                source="community",
            )
            profile = _single_projection(
                profile_payload,
                auth_user_id=auth_user_id,
                fields=("display_name", "avatar_url", "bio"),
                source="community",
                collection="profiles",
            )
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
    client: httpx.AsyncClient,
    auth_user_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    identity = await _auth_projection(client, auth_user_id, ("state", "username"))
    contact = await _auth_projection(
        client,
        auth_user_id,
        ("state", "email", "email_verified"),
    )
    return identity, contact
