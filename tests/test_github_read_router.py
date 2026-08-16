from __future__ import annotations

import asyncio
from collections import Counter
import logging

import httpx
import pytest

from app.services.github_read_router import (
    GitHubReadRouter,
    GitHubReadUnavailable,
    _configured_authenticated_base_urls,
)


def test_concurrent_requests_round_robin_across_all_healthy_routes() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"host": request.url.host})

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
                "https://github-c.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            responses = await asyncio.gather(
                *(router.get("/repos/example/plugin") for _ in range(6))
            )
        finally:
            await router.aclose()

        assert all(response.status_code == 200 for response in responses)

    asyncio.run(exercise())

    assert Counter(hosts) == {
        "github-a.example": 2,
        "github-b.example": 2,
        "github-c.example": 2,
    }


def test_authorization_is_only_sent_to_explicitly_trusted_routes() -> None:
    authorization_by_host: dict[str, str | None] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        authorization_by_host[request.url.host] = request.headers.get(
            "Authorization"
        )
        return httpx.Response(200)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://api.github.com",
                "https://github-proxy.example",
            ),
            authenticated_base_urls=("https://api.github.com",),
            transport=httpx.MockTransport(handle),
        )
        try:
            await router.get(
                "/repos/example/plugin",
                headers={"Authorization": "token production-secret"},
            )
            await router.get(
                "/repos/example/plugin",
                headers={"Authorization": "token production-secret"},
            )
        finally:
            await router.aclose()

    asyncio.run(exercise())

    assert authorization_by_host == {
        "api.github.com": "token production-secret",
        "github-proxy.example": None,
    }


def test_empty_authenticated_route_allowlist_trusts_no_route(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.github_read_router.settings.GITHUB_API_AUTH_BASE_URLS",
        "",
    )

    assert _configured_authenticated_base_urls() == ()


def test_network_failure_uses_one_other_route_and_temporarily_removes_it() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        hosts.append(host)
        if host == "github-a.example":
            raise httpx.ConnectTimeout("route A timed out", request=request)
        return httpx.Response(200, json={"host": host})

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            first = await router.get("/repos/example/plugin")
            second = await router.get("/repos/example/plugin")
        finally:
            await router.aclose()

        assert first.json() == {"host": "github-b.example"}
        assert second.json() == {"host": "github-b.example"}

    asyncio.run(exercise())

    assert hosts == [
        "github-a.example",
        "github-b.example",
        "github-b.example",
    ]


def test_redirect_loop_uses_one_other_route() -> None:
    business_hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        business_hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(302, headers={"Location": str(request.url)})
        return httpx.Response(200, json={"repository": "example/plugin"})

    async def exercise() -> dict:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get("/repos/example/plugin")
            return response.json()
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == {"repository": "example/plugin"}
    assert business_hosts[-1] == "github-b.example"


def test_route_state_changes_are_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    route_a_online = False

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rate_limit":
            return httpx.Response(200)
        if request.url.host == "github-a.example" and not route_a_online:
            raise httpx.ConnectTimeout("route unavailable", request=request)
        return httpx.Response(200)

    async def exercise() -> None:
        nonlocal route_a_online
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            await router.get("/repos/example/plugin")
            route_a_online = True
            await router.refresh_health()
        finally:
            await router.aclose()

    caplog.set_level(logging.INFO, logger="app.services.github_read_router")
    asyncio.run(exercise())

    state_changes = [
        record.getMessage()
        for record in caplog.records
        if "github.route_health_changed" in record.getMessage()
    ]
    assert state_changes == [
        "github.route_health_changed base_url=https://github-a.example "
        "healthy=false reason=ConnectTimeout",
        "github.route_health_changed base_url=https://github-a.example "
        "healthy=true reason=health_200",
    ]


def test_transient_http_failure_uses_one_other_route() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(503)
        return httpx.Response(200)

    async def exercise() -> int:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get("/repos/example/plugin")
            return response.status_code
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == 200
    assert hosts == ["github-a.example", "github-b.example"]


def test_invalid_json_success_response_uses_one_other_route() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(
                200,
                text="<html>proxy error</html>",
                headers={"Content-Type": "text/html"},
            )
        return httpx.Response(200, json={"repository": "example/plugin"})

    async def exercise() -> dict:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get(
                "/repos/example/plugin",
                expected_json_type=dict,
            )
            return response.json()
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == {"repository": "example/plugin"}
    assert hosts == ["github-a.example", "github-b.example"]


def test_invalid_json_shape_uses_one_other_route() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(200, json=[None])
        return httpx.Response(200, json=[{"tag_name": "v1.0.0"}])

    async def exercise() -> list:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get(
                "/repos/example/plugin/releases",
                expected_json_type=list,
                json_validator=lambda payload: all(
                    isinstance(item, dict) for item in payload
                ),
            )
            return response.json()
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == [{"tag_name": "v1.0.0"}]
    assert hosts == ["github-a.example", "github-b.example"]


def test_exhausted_github_rate_limit_uses_one_other_route() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(
                403,
                headers={"X-RateLimit-Remaining": "0"},
            )
        return httpx.Response(200)

    async def exercise() -> int:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get("/repos/example/plugin")
            return response.status_code
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == 200
    assert hosts == ["github-a.example", "github-b.example"]


def test_secondary_github_rate_limit_uses_one_other_route() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(403, headers={"Retry-After": "60"})
        return httpx.Response(200)

    async def exercise() -> int:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get("/repos/example/plugin")
            return response.status_code
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == 200
    assert hosts == ["github-a.example", "github-b.example"]


def test_secondary_rate_limit_message_without_headers_uses_other_route() -> None:
    hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "github-a.example":
            return httpx.Response(
                403,
                json={"message": "You have exceeded a secondary rate limit."},
            )
        return httpx.Response(200)

    async def exercise() -> int:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get("/repos/example/plugin")
            return response.status_code
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == 200
    assert hosts == ["github-a.example", "github-b.example"]


def test_single_route_preserves_one_retry_for_transient_network_failure() -> None:
    calls = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("transient timeout", request=request)
        return httpx.Response(200)

    async def exercise() -> int:
        router = GitHubReadRouter(
            base_urls=("https://github-a.example",),
            transport=httpx.MockTransport(handle),
        )
        try:
            response = await router.get("/repos/example/plugin")
            return response.status_code
        finally:
            await router.aclose()

    assert asyncio.run(exercise()) == 200
    assert calls == 2


def test_single_failed_route_stays_out_until_a_health_sweep_recovers_it() -> None:
    calls = 0

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("route unavailable", request=request)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=("https://github-a.example",),
            transport=httpx.MockTransport(handle),
        )
        try:
            await router.start()
            with pytest.raises(httpx.ConnectTimeout):
                await router.get("/repos/example/plugin")
            assert calls == 2

            with pytest.raises(GitHubReadUnavailable):
                await router.get("/repos/example/plugin")
            assert calls == 2
        finally:
            await router.aclose()

    asyncio.run(exercise())


def test_health_refresh_checks_routes_concurrently_and_restores_recovered_route() -> None:
    route_a_online = False
    health_started: set[str] = set()
    both_health_checks_started = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal route_a_online
        host = request.url.host
        if request.url.path == "/rate_limit":
            health_started.add(host)
            if len(health_started) == 2:
                both_health_checks_started.set()
            await asyncio.wait_for(both_health_checks_started.wait(), timeout=0.2)
            return httpx.Response(200)
        if host == "github-a.example" and not route_a_online:
            raise httpx.ConnectTimeout("route A timed out", request=request)
        return httpx.Response(200, json={"host": host})

    async def exercise() -> None:
        nonlocal route_a_online
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            first = await router.get("/repos/example/plugin")
            assert first.json() == {"host": "github-b.example"}

            route_a_online = True
            await router.refresh_health()
            restored = await router.get("/repos/example/plugin")
        finally:
            await router.aclose()

        assert restored.json() == {"host": "github-a.example"}

    asyncio.run(exercise())

    assert health_started == {"github-a.example", "github-b.example"}


@pytest.mark.parametrize(
    ("status_code", "headers"),
    [
        (429, {}),
        (403, {"X-RateLimit-Remaining": "0"}),
    ],
)
def test_health_refresh_does_not_restore_a_rate_limited_route(
    status_code: int,
    headers: dict[str, str],
) -> None:
    business_hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rate_limit":
            return httpx.Response(
                status_code if request.url.host == "github-a.example" else 200,
                headers=headers if request.url.host == "github-a.example" else {},
            )
        business_hosts.append(request.url.host)
        return httpx.Response(200)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            await router.refresh_health()
            await router.get("/repos/example/plugin")
        finally:
            await router.aclose()

    asyncio.run(exercise())

    assert business_hosts == ["github-b.example"]


@pytest.mark.parametrize("status_code", [401, 404])
def test_health_refresh_keeps_non_success_route_out_of_rotation(
    status_code: int,
) -> None:
    business_hosts: list[str] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rate_limit":
            return httpx.Response(
                status_code if request.url.host == "github-a.example" else 200,
            )
        business_hosts.append(request.url.host)
        return httpx.Response(200)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
        )
        try:
            await router.refresh_health()
            await router.get("/repos/example/plugin")
        finally:
            await router.aclose()

    asyncio.run(exercise())

    assert business_hosts == ["github-b.example"]


def test_starting_health_loop_twice_does_not_duplicate_probes() -> None:
    health_calls = 0
    first_sweep_finished = asyncio.Event()

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal health_calls
        if request.url.path == "/rate_limit":
            health_calls += 1
            if health_calls == 2:
                first_sweep_finished.set()
        return httpx.Response(200)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
            health_interval_seconds=0.01,
        )
        await router.start()
        await router.start()
        await asyncio.wait_for(first_sweep_finished.wait(), timeout=0.2)
        await asyncio.sleep(0)
        await router.aclose()

    asyncio.run(exercise())

    assert health_calls == 2


def test_router_can_restart_after_application_lifespan_closes_it() -> None:
    async def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=("https://github-a.example",),
            transport=httpx.MockTransport(handle),
            health_interval_seconds=3600,
        )
        await router.start()
        await asyncio.sleep(0)
        await router.aclose()

        await router.start()
        try:
            response = await router.get("/repos/example/plugin")
            assert response.status_code == 200
        finally:
            await router.aclose()

    asyncio.run(exercise())


def test_router_rebuilds_concurrency_limits_for_a_new_event_loop() -> None:
    calls = 0

    async def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return httpx.Response(200)

    router = GitHubReadRouter(
        base_urls=("https://github-a.example",),
        transport=httpx.MockTransport(handle),
        health_interval_seconds=3600,
        max_concurrency=1,
        per_route_concurrency=1,
    )

    async def exercise_one_lifespan() -> None:
        await router.start()
        try:
            responses = await asyncio.gather(
                router.get("/repos/example/one"),
                router.get("/repos/example/two"),
            )
            assert [response.status_code for response in responses] == [200, 200]
        finally:
            await router.aclose()

    asyncio.run(exercise_one_lifespan())
    asyncio.run(exercise_one_lifespan())

    assert calls == 4


def test_route_concurrency_is_bounded_without_serializing_other_requests() -> None:
    in_flight = 0
    peak_in_flight = 0

    async def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak_in_flight
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return httpx.Response(200)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=("https://github-a.example",),
            transport=httpx.MockTransport(handle),
            max_concurrency=2,
            per_route_concurrency=2,
        )
        try:
            await asyncio.gather(
                *(router.get("/repos/example/plugin") for _ in range(5))
            )
        finally:
            await router.aclose()

    asyncio.run(exercise())

    assert peak_in_flight == 2


def test_request_total_deadline_bounds_route_failover() -> None:
    async def handle(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.1)
        return httpx.Response(200, request=request)

    async def exercise() -> None:
        router = GitHubReadRouter(
            base_urls=(
                "https://github-a.example",
                "https://github-b.example",
            ),
            transport=httpx.MockTransport(handle),
            total_timeout_seconds=0.02,
        )
        try:
            with pytest.raises(httpx.ReadTimeout):
                await router.get("/repos/example/plugin")
        finally:
            await router.aclose()

    asyncio.run(exercise())
