from __future__ import annotations

import httpx
import pytest

from app.services.repository_target_resolver import GitHubRepositoryTargetResolver


pytestmark = pytest.mark.asyncio


async def test_resolver_locks_the_default_branch_to_an_immutable_commit():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/repos/Project-N-E-K-O/n.e.k.o_plugin_demo":
            return httpx.Response(200, json={"default_branch": "main"})
        if request.url.path == "/repos/Project-N-E-K-O/n.e.k.o_plugin_demo/commits/main":
            return httpx.Response(200, json={"sha": "a" * 40})
        return httpx.Response(404)

    resolver = GitHubRepositoryTargetResolver(
        token="test-token",
        transport=httpx.MockTransport(handler),
    )
    target = await resolver.resolve(
        "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_demo",
        submitted_ref=None,
        claimed_commit=None,
    )

    assert target.submitted_ref == "main"
    assert target.commit_sha == "a" * 40
    assert target.commit_url.endswith("/commit/" + "a" * 40)
    assert calls == [
        "/repos/Project-N-E-K-O/n.e.k.o_plugin_demo",
        "/repos/Project-N-E-K-O/n.e.k.o_plugin_demo/commits/main",
    ]


async def test_resolver_can_use_a_configured_github_api_boundary():
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"sha": "d" * 40})

    resolver = GitHubRepositoryTargetResolver(
        api_base_url="http://127.0.0.1:4399",
        transport=httpx.MockTransport(handler),
    )
    await resolver.resolve(
        "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_demo",
        submitted_ref="main",
        claimed_commit=None,
    )

    assert requested_urls == [
        "http://127.0.0.1:4399/repos/Project-N-E-K-O/n.e.k.o_plugin_demo/commits/main"
    ]


async def test_resolver_verifies_a_claimed_full_commit_without_trusting_a_moving_ref():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/commits/main")
        return httpx.Response(200, json={"sha": "b" * 40})

    resolver = GitHubRepositoryTargetResolver(transport=httpx.MockTransport(handler))
    target = await resolver.resolve(
        "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_demo",
        submitted_ref="main",
        claimed_commit="b" * 40,
    )

    assert target.submitted_ref == "main"
    assert target.commit_sha == "b" * 40


async def test_resolver_rejects_a_claimed_commit_that_is_not_the_ref_head():
    resolver = GitHubRepositoryTargetResolver(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"sha": "c" * 40})
            if request.url.path.endswith("/commits/main")
            else httpx.Response(404)
        )
    )

    with pytest.raises(ValueError, match="与提交值不一致"):
        await resolver.resolve(
            "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_demo",
            submitted_ref="main",
            claimed_commit="b" * 40,
        )


async def test_resolver_rejects_non_github_or_missing_targets():
    resolver = GitHubRepositoryTargetResolver(
        transport=httpx.MockTransport(lambda _request: httpx.Response(404))
    )

    with pytest.raises(ValueError, match="GitHub HTTPS"):
        await resolver.resolve(
            "https://example.com/owner/repository",
            submitted_ref="main",
            claimed_commit=None,
        )
    with pytest.raises(ValueError, match="不存在或不可访问"):
        await resolver.resolve(
            "https://github.com/owner/repository",
            submitted_ref="missing",
            claimed_commit=None,
        )
