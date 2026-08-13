"""Shared client for the Auth and community projection protocols."""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

import httpx

from app.core.config import settings


ProjectionSource = Literal["auth", "community"]
AUTH_USER_STATES = frozenset(
    {"active", "deletion_scheduled", "disabled", "deleted"}
)
_PUBLIC_CACHE_TTL_SECONDS = 5.0
_FAILURE_COOLDOWN_SECONDS = 2.0
_WARNING_INTERVAL_SECONDS = 60.0
_MAX_CACHE_ENTRIES = 2048

logger = logging.getLogger(__name__)


class ProjectionSourceUnavailable(RuntimeError):
    def __init__(self, source: ProjectionSource) -> None:
        self.source = source
        super().__init__(f"{source} personalization source is unavailable")


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    expires_at: float
    value: dict[str, Any] | None


_client: httpx.AsyncClient | None = None
_cache: OrderedDict[tuple[object, ...], _CacheEntry] = OrderedDict()
_failure_until: dict[tuple[ProjectionSource, str], float] = {}
_last_warning_at: dict[tuple[ProjectionSource, str], float] = {}


def public_projection_cache_ttl() -> float:
    return _PUBLIC_CACHE_TTL_SECONDS


def reset_projection_runtime() -> None:
    """Clear short-lived process state, primarily for deterministic tests."""
    _cache.clear()
    _failure_until.clear()
    _last_warning_at.clear()


async def close_projection_client() -> None:
    global _client
    client, _client = _client, None
    reset_projection_runtime()
    if client is not None:
        await client.aclose()


def _shared_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=settings.PERSONALIZATION_TIMEOUT_SECONDS,
        )
    return _client


def _warn_unavailable(source: ProjectionSource, reason: str) -> None:
    now = monotonic()
    key = (source, reason)
    last_warning = _last_warning_at.get(key)
    if last_warning is not None and now - last_warning < _WARNING_INTERVAL_SECONDS:
        return
    _last_warning_at[key] = now
    logger.warning(
        "personalization_projection_unavailable source=%s reason=%s",
        source,
        reason,
    )


def _failure_reason(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"http_{exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.RequestError):
        return "network"
    return "invalid_response"


def _validate_partition(
    payload: object,
    *,
    source: ProjectionSource,
    requested: list[str],
    collection: str,
    fields: tuple[str, ...],
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    if not isinstance(payload, dict):
        raise ValueError("response must be an object")
    values = payload.get(collection)
    missing = payload.get("missing")
    if not isinstance(values, dict) or not isinstance(missing, list):
        raise ValueError("response does not contain a partition")
    missing_set = set(missing)
    if (
        set(values) | missing_set != set(requested)
        or set(values) & missing_set
        or len(missing) != len(missing_set)
    ):
        raise ValueError("response does not partition the request")
    for identity, value in values.items():
        if identity not in requested or not isinstance(value, dict):
            raise ValueError("response contains an invalid identity")
        if set(value) != set(fields):
            raise ValueError("projection is incomplete")
        if (
            source == "auth"
            and "state" in fields
            and value.get("state") not in AUTH_USER_STATES
        ):
            raise ValueError("Auth lifecycle state is invalid")
    return values, missing_set


def _cache_key(
    source: ProjectionSource,
    url: str,
    fields: tuple[str, ...],
    identity: str,
) -> tuple[object, ...]:
    return source, url, fields, identity


def _cached_value(key: tuple[object, ...], now: float) -> tuple[bool, dict[str, Any] | None]:
    entry = _cache.get(key)
    if entry is None:
        return False, None
    if entry.expires_at <= now:
        del _cache[key]
        return False, None
    _cache.move_to_end(key)
    return True, entry.value.copy() if entry.value is not None else None


def _store_cached_value(
    key: tuple[object, ...],
    value: dict[str, Any] | None,
    *,
    expires_at: float,
) -> None:
    _cache[key] = _CacheEntry(
        expires_at=expires_at,
        value=value.copy() if value is not None else None,
    )
    _cache.move_to_end(key)
    while len(_cache) > _MAX_CACHE_ENTRIES:
        _cache.popitem(last=False)


async def query_projection(
    *,
    source: ProjectionSource,
    url: str,
    header: str,
    token: str,
    identities: list[str],
    identity_field: str,
    collection: str,
    fields: tuple[str, ...],
    cache_ttl_seconds: float = 0,
) -> dict[str, dict[str, Any]]:
    """Return a validated projection partition, excluding missing identities."""
    requested = list(dict.fromkeys(identities))
    if not requested:
        return {}

    now = monotonic()
    values: dict[str, dict[str, Any]] = {}
    uncached: list[str] = []
    if cache_ttl_seconds > 0:
        for identity in requested:
            hit, value = _cached_value(
                _cache_key(source, url, fields, identity),
                now,
            )
            if not hit:
                uncached.append(identity)
            elif value is not None:
                values[identity] = value
    else:
        uncached = requested
    if not uncached:
        return values

    failure_key = (source, url)
    if _failure_until.get(failure_key, 0) > now:
        raise ProjectionSourceUnavailable(source)

    try:
        response = await _shared_client().post(
            url,
            headers={header: token, "accept": "application/json"},
            json={identity_field: uncached, "fields": list(fields)},
        )
        response.raise_for_status()
        fresh_values, missing = _validate_partition(
            response.json(),
            source=source,
            requested=uncached,
            collection=collection,
            fields=fields,
        )
    except (httpx.HTTPError, TypeError, ValueError) as exc:
        reason = _failure_reason(exc)
        _failure_until[failure_key] = monotonic() + _FAILURE_COOLDOWN_SECONDS
        _warn_unavailable(source, reason)
        raise ProjectionSourceUnavailable(source) from exc

    _failure_until.pop(failure_key, None)
    values.update(fresh_values)
    if cache_ttl_seconds > 0:
        expires_at = now + cache_ttl_seconds
        for identity in uncached:
            _store_cached_value(
                _cache_key(source, url, fields, identity),
                None if identity in missing else fresh_values[identity],
                expires_at=expires_at,
            )
    return values
