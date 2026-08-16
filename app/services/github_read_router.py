"""Small in-memory router for idempotent GitHub reads."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
import logging
from typing import Callable, Iterable

import httpx

from app.core.config import settings


logger = logging.getLogger(__name__)


class GitHubReadUnavailable(RuntimeError):
    """No configured GitHub read route can currently serve the request."""


@dataclass
class _Route:
    base_url: str
    semaphore: asyncio.Semaphore
    authenticated: bool
    healthy: bool = True


class GitHubReadRouter:
    """Round-robin idempotent reads across currently healthy GitHub routes."""

    def __init__(
        self,
        *,
        base_urls: Iterable[str],
        authenticated_base_urls: Iterable[str] = (),
        transport: httpx.AsyncBaseTransport | None = None,
        health_interval_seconds: float = 60.0,
        max_concurrency: int = 8,
        per_route_concurrency: int = 4,
        total_timeout_seconds: float = 15.0,
    ) -> None:
        if max_concurrency < 1 or per_route_concurrency < 1:
            raise ValueError("GitHub concurrency limits must be positive")
        authenticated = {
            url.strip().rstrip("/")
            for url in authenticated_base_urls
            if url.strip()
        }
        routes = tuple(
            _Route(
                base_url=url.rstrip("/"),
                semaphore=asyncio.Semaphore(per_route_concurrency),
                authenticated=url.rstrip("/") in authenticated,
            )
            for url in base_urls
            if url.strip()
        )
        if not routes:
            raise ValueError("at least one GitHub API route is required")
        if health_interval_seconds <= 0:
            raise ValueError("health interval must be positive")
        if total_timeout_seconds <= 0:
            raise ValueError("GitHub total timeout must be positive")
        self._routes = routes
        self._cursor = 0
        self._health_interval_seconds = health_interval_seconds
        self._total_timeout_seconds = total_timeout_seconds
        self._health_task: asyncio.Task[None] | None = None
        self._transport = transport
        self._max_concurrency = max_concurrency
        self._per_route_concurrency = per_route_concurrency
        self._global_semaphore = asyncio.Semaphore(max_concurrency)
        self._client = self._new_client()

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self._transport,
            follow_redirects=True,
            timeout=httpx.Timeout(6.0, connect=3.0),
            limits=httpx.Limits(
                max_connections=self._max_concurrency,
                max_keepalive_connections=self._max_concurrency,
            ),
        )

    async def start(self) -> None:
        """Start one low-frequency health loop without blocking callers."""
        if self._client.is_closed:
            self._client = self._new_client()
            self._global_semaphore = asyncio.Semaphore(self._max_concurrency)
            for route in self._routes:
                route.healthy = True
                route.semaphore = asyncio.Semaphore(self._per_route_concurrency)
        if self._health_task is None or self._health_task.done():
            self._health_task = asyncio.create_task(self._health_loop())

    async def _health_loop(self) -> None:
        while True:
            await asyncio.sleep(self._health_interval_seconds)
            try:
                await self.refresh_health()
            except Exception:
                logger.exception("github.route_health_sweep_failed")

    async def get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        expected_json_type: type[dict] | type[list] | None = None,
        json_validator: Callable[[object], bool] | None = None,
    ) -> httpx.Response:
        if not path.startswith("/"):
            raise ValueError("GitHub API path must start with '/'")
        try:
            async with asyncio.timeout(self._total_timeout_seconds):
                return await self._get(
                    path,
                    headers=headers,
                    params=params,
                    expected_json_type=expected_json_type,
                    json_validator=json_validator,
                )
        except TimeoutError as error:
            raise httpx.ReadTimeout(
                "GitHub route deadline exceeded",
            ) from error

    async def _get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None,
        params: dict[str, str] | None,
        expected_json_type: type[dict] | type[list] | None,
        json_validator: Callable[[object], bool] | None,
    ) -> httpx.Response:
        attempted: set[str] = set()
        last_error: Exception | None = None
        last_response: httpx.Response | None = None
        for _attempt in range(2):
            healthy = [
                route
                for route in self._routes
                if route.healthy
                and (
                    len(self._routes) == 1
                    or route.base_url not in attempted
                )
            ]
            if not healthy:
                break
            route = healthy[self._cursor % len(healthy)]
            self._cursor += 1
            attempted.add(route.base_url)
            try:
                async with self._global_semaphore, route.semaphore:
                    response = await self._client.get(
                        f"{route.base_url}{path}",
                        headers=_route_headers(route, headers),
                        params=params,
                    )
                if _is_temporarily_unavailable(response):
                    if self._should_cool_down_route(attempt=_attempt):
                        self._set_route_health(
                            route,
                            healthy=False,
                            reason=_response_failure_reason(response),
                        )
                    last_response = response
                    continue
                if response.is_success and (
                    expected_json_type is not None or json_validator is not None
                ):
                    try:
                        payload = response.json()
                    except ValueError:
                        payload = None
                    try:
                        valid_json = (
                            expected_json_type is None
                            or isinstance(payload, expected_json_type)
                        ) and (
                            json_validator is None or json_validator(payload)
                        )
                    except (AttributeError, TypeError, ValueError):
                        valid_json = False
                    if not valid_json:
                        if self._should_cool_down_route(attempt=_attempt):
                            self._set_route_health(
                                route,
                                healthy=False,
                                reason="invalid_json",
                            )
                        last_error = GitHubReadUnavailable(
                            "GitHub route returned invalid JSON"
                        )
                        continue
                return response
            except httpx.RequestError as error:
                if self._should_cool_down_route(attempt=_attempt):
                    self._set_route_health(
                        route,
                        healthy=False,
                        reason=type(error).__name__,
                    )
                last_error = error

        if last_error is not None:
            raise last_error
        if last_response is not None:
            return last_response
        raise GitHubReadUnavailable("no healthy GitHub API routes")

    def _should_cool_down_route(self, *, attempt: int) -> bool:
        if len(self._routes) > 1:
            return True
        return (
            attempt == 1
            and self._health_task is not None
            and not self._health_task.done()
        )

    @staticmethod
    def _set_route_health(
        route: _Route,
        *,
        healthy: bool,
        reason: str,
    ) -> None:
        if route.healthy == healthy:
            return
        route.healthy = healthy
        log = logger.info if healthy else logger.warning
        log(
            "github.route_health_changed base_url=%s healthy=%s reason=%s",
            route.base_url,
            str(healthy).lower(),
            reason,
        )

    async def refresh_health(self) -> None:
        """Probe every configured route concurrently and refresh availability."""

        async def probe(route: _Route) -> None:
            try:
                response = await self._client.get(
                    f"{route.base_url}/rate_limit",
                    headers=_route_headers(route, _health_headers()),
                )
                healthy = (
                    response.is_success or response.status_code == 304
                ) and not _is_temporarily_unavailable(response)
                self._set_route_health(
                    route,
                    healthy=healthy,
                    reason=f"health_{response.status_code}",
                )
            except httpx.RequestError as error:
                self._set_route_health(
                    route,
                    healthy=False,
                    reason=type(error).__name__,
                )

        await asyncio.gather(*(probe(route) for route in self._routes))

    async def aclose(self) -> None:
        if self._health_task is not None:
            self._health_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._health_task
            self._health_task = None
        await self._client.aclose()


def _is_temporarily_unavailable(response: httpx.Response) -> bool:
    return (
        response.status_code == 429
        or response.status_code >= 500
        or (
            response.status_code == 403
            and (
                response.headers.get("X-RateLimit-Remaining") == "0"
                or response.headers.get("Retry-After") is not None
                or _has_secondary_rate_limit_message(response)
            )
        )
    )


def _has_secondary_rate_limit_message(response: httpx.Response) -> bool:
    try:
        payload = response.json()
        message = payload.get("message") if isinstance(payload, dict) else ""
    except ValueError:
        message = response.text
    normalized = str(message or "").casefold()
    return (
        "secondary rate limit" in normalized
        or "abuse detection" in normalized
    )


def _response_failure_reason(response: httpx.Response) -> str:
    if response.status_code == 403:
        return "http_403_rate_limit"
    return f"http_{response.status_code}"


def _health_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"
    return headers


def _route_headers(
    route: _Route,
    headers: dict[str, str] | None,
) -> dict[str, str] | None:
    if headers is None or route.authenticated:
        return headers
    return {
        name: value
        for name, value in headers.items()
        if name.lower() != "authorization"
    }


def _configured_base_urls() -> tuple[str, ...]:
    configured = settings.GITHUB_API_BASE_URLS.strip()
    candidates = (
        configured.split(",")
        if configured
        else [settings.GITHUB_API_BASE_URL]
    )
    return tuple(dict.fromkeys(url.strip() for url in candidates if url.strip()))


def _configured_authenticated_base_urls() -> tuple[str, ...]:
    configured = settings.GITHUB_API_AUTH_BASE_URLS.strip()
    candidates = configured.split(",") if configured else []
    return tuple(dict.fromkeys(url.strip() for url in candidates if url.strip()))


github_read_router = GitHubReadRouter(
    base_urls=_configured_base_urls(),
    authenticated_base_urls=_configured_authenticated_base_urls(),
)


async def start_github_read_router() -> None:
    await github_read_router.start()


async def close_github_read_router() -> None:
    await github_read_router.aclose()


__all__ = [
    "GitHubReadRouter",
    "GitHubReadUnavailable",
    "close_github_read_router",
    "github_read_router",
    "start_github_read_router",
]
