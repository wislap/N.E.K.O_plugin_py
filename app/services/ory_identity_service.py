from __future__ import annotations
from app.i18n import tr

import re
from hashlib import sha256
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import utc_now
from app.models.user import User


PLACEHOLDER_EMAIL_DOMAIN = "ory.project-neko.cn"
PLACEHOLDER_EMAIL_LOCAL_MAX_LENGTH = 64


class OryIdentityConflictError(Exception):
    """Raised when one Ory identity would take over another Market user."""


async def sync_ory_user(db: AsyncSession, claims: dict[str, Any]) -> User:
    subject = claims["sub"]
    auth_user_id = _auth_user_id_from_claims(claims)
    legacy_subject = _legacy_subject_from_claims(claims)
    email = _email_from_claims(claims)
    email_verified = bool(claims.get("email_verified"))
    now = utc_now()

    loaded_by_auth_user_id = False
    user = await load_user_by_auth_user_id(db, auth_user_id) if auth_user_id else None
    if user is not None:
        loaded_by_auth_user_id = True
    if user is None:
        user = await load_user_by_subject(db, legacy_subject or subject)
    email_owner = await load_user_by_email(db, email)

    if user is None and email_owner is not None:
        if auth_user_id and email_owner.auth_user_id and email_owner.auth_user_id != auth_user_id:
            raise OryIdentityConflictError(tr('api.auto.ory_identity_service.emailIsAlreadyBoundToAnotherAuthUser'))
        if legacy_subject and email_owner.ory_subject and email_owner.ory_subject != legacy_subject:
            raise OryIdentityConflictError(tr('api.auto.ory_identity_service.theMailboxIsAlreadyBoundToAnotherOry'))
        if settings.REQUIRE_EMAIL_VERIFICATION and not email_verified:
            raise OryIdentityConflictError(tr('api.auto.ory_identity_service.theEmailIsNotVerifiedAndExistingMarket'))
        if auth_user_id:
            email_owner.auth_user_id = auth_user_id
        if legacy_subject:
            email_owner.ory_subject = legacy_subject
        user = email_owner

    if user is None:
        user = User(
            auth_user_id=auth_user_id,
            ory_subject=legacy_subject or (None if auth_user_id else subject),
            username=await unique_username(db, _username_from_claims(claims)),
            email=email,
            display_name=claims.get("name") or claims.get("preferred_username"),
            hashed_password="",
            is_active=True,
            must_change_password=False,
            email_verified_at=now if email_verified else None,
            last_login=now,
        )
        db.add(user)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            existing = await load_user_by_auth_user_id(db, auth_user_id) if auth_user_id else None
            if existing is None:
                existing = await load_user_by_subject(db, legacy_subject or subject)
            if existing is not None:
                return existing
            raise OryIdentityConflictError(tr('api.auto.ory_identity_service.oryIdentitySynchronizationEncountersMarketUserUniqueConstraint2')) from exc
        if auth_user_id:
            return await load_user_by_auth_user_id(db, auth_user_id) or user
        return await load_user_by_subject(db, legacy_subject or subject) or user

    if email_owner is not None and email_owner.id != user.id:
        raise OryIdentityConflictError(tr('api.auto.ory_identity_service.emailAlreadyBelongsToAnotherMarketUser'))

    upgrades_legacy_identity_projection = False
    if auth_user_id and user.auth_user_id not in {None, auth_user_id}:
        upgrades_legacy_identity_projection = (
            legacy_subject is not None
            and not loaded_by_auth_user_id
            and user.auth_user_id == legacy_subject
            and user.ory_subject == legacy_subject
        )
        if not upgrades_legacy_identity_projection:
            raise OryIdentityConflictError(tr('api.auto.ory_identity_service.theCurrentMarketUserIsBoundToAnother2'))
    if legacy_subject and not loaded_by_auth_user_id and user.ory_subject not in {None, legacy_subject}:
        raise OryIdentityConflictError(tr('api.auto.ory_identity_service.theCurrentMarketUserIsBoundToAnother'))

    if upgrades_legacy_identity_projection:
        try:
            result = await db.execute(
                update(User)
                .where(User.id == user.id)
                .where(User.auth_user_id == legacy_subject)
                .where(User.ory_subject == legacy_subject)
                .values(auth_user_id=auth_user_id)
                .execution_options(synchronize_session="fetch")
            )
        except IntegrityError as exc:
            await db.rollback()
            raise OryIdentityConflictError(
                tr('api.auto.ory_identity_service.theCurrentAuthUserIsBoundToAnother')
            ) from exc
        if result.rowcount != 1:
            await db.rollback()
            raise OryIdentityConflictError(tr('api.auto.ory_identity_service.theCurrentMarketUserBindingHasChangedPlease'))

    if auth_user_id:
        user.auth_user_id = auth_user_id
    if legacy_subject and user.ory_subject in {None, legacy_subject}:
        user.ory_subject = legacy_subject
    email_changed = user.email != email
    user.email = email
    user.display_name = claims.get("name") or user.display_name
    user.last_login = now
    if email_verified and (email_changed or user.email_verified_at is None):
        user.email_verified_at = now
    elif email_changed:
        user.email_verified_at = None
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise OryIdentityConflictError(tr('api.auto.ory_identity_service.oryIdentitySynchronizationEncountersMarketUserUniqueConstraint2')) from exc
    if auth_user_id:
        return await load_user_by_auth_user_id(db, auth_user_id) or user
    return await load_user_by_subject(db, legacy_subject or subject) or user


def user_load_options():
    return ()


async def load_user_by_subject(db: AsyncSession, subject: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*user_load_options())
        .where(User.ory_subject == subject)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def load_user_by_auth_user_id(db: AsyncSession, auth_user_id: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*user_load_options())
        .where(User.auth_user_id == auth_user_id)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def load_user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*user_load_options())
        .where(User.email == email)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def unique_username(db: AsyncSession, desired: str) -> str:
    base = desired[:50]
    candidate = base
    suffix = 2
    while await db.scalar(select(User.id).where(User.username == candidate)):
        suffix_text = f"-{suffix}"
        candidate = f"{base[:50 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return candidate


def _username_from_claims(claims: dict[str, Any]) -> str:
    raw = claims.get("preferred_username") or claims.get("email") or claims["sub"]
    raw = str(raw).split("@", 1)[0]
    username = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-_").lower()
    if len(username) < 3:
        username = f"ory-{username or 'user'}"
    return username


def _email_from_claims(claims: dict[str, Any]) -> str:
    email = claims.get("email")
    if isinstance(email, str) and email.strip():
        return email.strip().lower()
    return _placeholder_email_for_subject(
        _legacy_subject_from_claims(claims) or claims["sub"]
    )


def _auth_user_id_from_claims(claims: dict[str, Any]) -> str | None:
    value = claims.get("auth_user_id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    subject = claims.get("sub")
    identity_id = claims.get("identity_id") or claims.get("kratos_identity_id")
    if (
        isinstance(subject, str)
        and subject.strip()
        and isinstance(identity_id, str)
        and identity_id.strip()
        and subject.strip() != identity_id.strip()
    ):
        return subject.strip()
    return None


def _legacy_subject_from_claims(claims: dict[str, Any]) -> str | None:
    for key in ("identity_id", "kratos_identity_id"):
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if _auth_user_id_from_claims(claims):
        return None
    subject = claims.get("sub")
    return subject.strip() if isinstance(subject, str) and subject.strip() else None


def _placeholder_email_for_subject(subject: Any) -> str:
    raw_subject = str(subject)
    local_part = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_subject).strip("-._")
    if not local_part:
        local_part = "ory-user"
    if len(local_part) > PLACEHOLDER_EMAIL_LOCAL_MAX_LENGTH:
        digest = sha256(raw_subject.encode("utf-8")).hexdigest()[:12]
        prefix_length = PLACEHOLDER_EMAIL_LOCAL_MAX_LENGTH - len(digest) - 1
        local_part = f"{local_part[:prefix_length].rstrip('-._')}-{digest}"
    return f"{local_part}@{PLACEHOLDER_EMAIL_DOMAIN}".lower()
