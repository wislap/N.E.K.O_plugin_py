from __future__ import annotations

import asyncio
import hashlib
import io
import json
import zipfile

import httpx
import pytest
import respx
from sqlalchemy import select

from app.models import Notification, Plugin, PluginStatus, Version
from tests.conftest import build_zip_with_metadata
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    create_draft,
    real_sqlite_market,  # noqa: F401
    seed_approved_plugin,
)

pytestmark = pytest.mark.asyncio

_SOURCE_REPOSITORY = "Project-N-E-K-O/N.E.K.O"
_VERIFIER_COMMIT = "f" * 40
_VERIFICATION_SUMMARY = "标准 GitHub Actions 发布证据已通过校验"


class _TwoReleaseResolveGate:
    def __init__(self, expected_tags: set[str]) -> None:
        self.expected_tags = expected_tags
        self.arrivals: list[str] = []
        self.released_arrivals: tuple[str, ...] | None = None
        self._ready = asyncio.Event()

    async def respond(self, *, tag: str, payload: dict) -> httpx.Response:
        if not self._ready.is_set():
            self.arrivals.append(tag)
            if len(self.arrivals) == len(self.expected_tags):
                assert set(self.arrivals) == self.expected_tags
                self.released_arrivals = tuple(self.arrivals)
                self._ready.set()
        await asyncio.wait_for(self._ready.wait(), timeout=5)
        return httpx.Response(200, json=payload)


class _HeldReleaseResolveGate:
    def __init__(self) -> None:
        self.arrived = asyncio.Event()
        self.release = asyncio.Event()

    async def respond(self, *, tag: str, payload: dict) -> httpx.Response:
        self.arrived.set()
        await asyncio.wait_for(self.release.wait(), timeout=5)
        return httpx.Response(200, json=payload)


class _PublishYankArrivalGate:
    """Rendezvous a publish at GitHub with a yank at the public HTTP seam."""

    def __init__(
        self,
        *,
        tag: str,
        yank_path: str,
        release_order: str,
    ) -> None:
        assert release_order in {"yank_first", "publish_first", "race"}
        self.tag = tag
        self.yank_path = yank_path
        self.release_order = release_order
        self.external_arrivals: list[str] = []
        self.request_arrivals: list[str] = []
        self.released_arrivals: tuple[str, str] | None = None
        self.completion_order: list[str] = []
        self._external_arrived = asyncio.Event()
        self._request_arrived = asyncio.Event()
        self._ready = asyncio.Event()
        self._publish_completed = asyncio.Event()
        self._yank_completed = asyncio.Event()

    def _release_if_ready(self) -> None:
        if self._external_arrived.is_set() and self._request_arrived.is_set():
            self.released_arrivals = (
                self.external_arrivals[0],
                self.request_arrivals[0],
            )
            self._ready.set()

    async def respond(self, *, tag: str, payload: dict) -> httpx.Response:
        assert tag == self.tag
        self.external_arrivals.append(tag)
        assert self.external_arrivals == [self.tag]
        self._external_arrived.set()
        self._release_if_ready()
        await asyncio.wait_for(self._ready.wait(), timeout=5)
        if self.release_order == "yank_first":
            await asyncio.wait_for(self._yank_completed.wait(), timeout=5)
        return httpx.Response(200, json=payload)

    async def observe_request(self, request: httpx.Request) -> None:
        if request.method != "POST" or request.url.path != self.yank_path:
            return
        self.request_arrivals.append(request.url.path)
        assert self.request_arrivals == [self.yank_path]
        self._request_arrived.set()
        self._release_if_ready()
        await asyncio.wait_for(self._ready.wait(), timeout=5)
        if self.release_order == "publish_first":
            await asyncio.wait_for(self._publish_completed.wait(), timeout=5)

    def mark_completed(self, operation: str) -> None:
        assert operation in {"publish", "yank"}
        self.completion_order.append(operation)
        if operation == "publish":
            self._publish_completed.set()
        else:
            self._yank_completed.set()


@pytest.fixture
def gated_github_boundary():
    with respx.mock(assert_all_called=False) as router:
        yield router


def _register_gated_release(
    router,
    gate: _TwoReleaseResolveGate | _HeldReleaseResolveGate,
    *,
    asset_bytes: bytes,
    payload_hash: str,
    tag: str,
    owner: str,
    repository: str,
    asset_name: str,
    source_commit: str,
    workflow_run_id: int,
    artifact_id: int,
) -> dict[str, str | None]:
    package_sha256 = hashlib.sha256(asset_bytes).hexdigest()
    release_url = f"https://github.com/{owner}/{repository}/releases/tag/{tag}"
    package_url = (
        f"https://github.com/{owner}/{repository}/releases/download/"
        f"{tag}/{asset_name}"
    )
    evidence_url = (
        f"https://github.com/{owner}/{repository}/releases/download/"
        f"{tag}/market-evidence.json"
    )
    release_tag = tag.removeprefix("v").removeprefix("V")
    expected_plugin_id = asset_name.removesuffix(".neko-plugin")
    evidence = {
        "schema_version": 1,
        "mode": "release",
        "ref_type": "tag",
        "ref_name": tag,
        "plugin_id": expected_plugin_id,
        "version": release_tag,
        "source_commit": source_commit,
        "workflow_run_id": workflow_run_id,
        "neko_repository": _SOURCE_REPOSITORY,
        "neko_commit": _VERIFIER_COMMIT,
        "package": {
            "name": asset_name,
            "sha256": package_sha256,
            "size": len(asset_bytes),
            "payload_hash": payload_hash,
        },
    }
    evidence_bytes = json.dumps(evidence, sort_keys=True).encode()
    artifact_buffer = io.BytesIO()
    with zipfile.ZipFile(
        artifact_buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as archive:
        archive.writestr("market-evidence.json", evidence_bytes)
    artifact_bytes = artifact_buffer.getvalue()
    evidence_asset_id = artifact_id + 10_000
    release_payload = {
        "tag_name": tag,
        "html_url": release_url,
        "target_commitish": source_commit,
        "assets": [
            {
                "name": asset_name,
                "browser_download_url": package_url,
                "size": len(asset_bytes),
                "digest": f"sha256:{package_sha256}",
            },
            {
                "id": evidence_asset_id,
                "name": "market-evidence.json",
                "browser_download_url": evidence_url,
                "size": len(evidence_bytes),
            },
        ],
    }

    async def gated_metadata(_request: httpx.Request) -> httpx.Response:
        return await gate.respond(tag=tag, payload=release_payload)

    api_root = f"https://api.github.com/repos/{owner}/{repository}"
    router.get(f"{api_root}/releases/tags/{tag}").mock(
        side_effect=gated_metadata
    )
    router.get(f"{api_root}/releases/assets/{evidence_asset_id}").mock(
        return_value=httpx.Response(200, content=evidence_bytes)
    )
    router.get(f"{api_root}/actions/runs/{workflow_run_id}").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "completed",
                "conclusion": "success",
                "event": "push",
                "head_branch": tag,
                "path": ".github/workflows/release.yml",
                "head_sha": source_commit,
                "referenced_workflows": [
                    {
                        "path": (
                            f"{_SOURCE_REPOSITORY}/.github/workflows/"
                            "plugin-market-release.yml@main"
                        ),
                        "sha": _VERIFIER_COMMIT,
                    }
                ],
            },
        )
    )
    artifact_url = f"{api_root}/actions/artifacts/{artifact_id}/zip"
    router.get(
        f"{api_root}/actions/runs/{workflow_run_id}/artifacts",
        params={"per_page": "100"},
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "total_count": 1,
                "artifacts": [
                    {
                        "id": artifact_id,
                        "name": f"{expected_plugin_id}-market-evidence",
                        "expired": False,
                        "size_in_bytes": len(artifact_bytes),
                        "archive_download_url": artifact_url,
                    }
                ],
            },
        )
    )
    router.get(artifact_url).mock(
        return_value=httpx.Response(200, content=artifact_bytes)
    )
    return {
        "version": release_tag,
        "channel": "stable",
        "yanked_at": None,
        "release_url": release_url,
        "release_tag": release_tag,
        "download_url": package_url,
        "package_url": package_url,
        "package_sha256": package_sha256,
        "payload_hash": payload_hash,
        "source_commit": source_commit,
        "source_repo_url": f"https://github.com/{owner}/{repository}",
        "verification_status": "passed",
        "verification_summary": _VERIFICATION_SUMMARY,
    }


def _assert_public_frozen_facts(
    actual: dict,
    expected: dict[str, object],
) -> None:
    for field, expected_value in expected.items():
        assert actual[field] == expected_value, (field, actual, expected)


def _assert_database_frozen_facts(
    actual: Version,
    expected: dict[str, object],
) -> None:
    for field, expected_value in expected.items():
        assert getattr(actual, field) == expected_value, (field, actual, expected)


async def _publish_release(
    system: RealSqliteMarket,
    *,
    plugin_id: int,
    release_url: str,
) -> dict:
    response = await system.client.post(
        f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
        headers=authorization(),
        json={"release_url": release_url, "channel": "stable"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_same_release_concurrent_publish_has_one_frozen_latest_version(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    mock_github_release,
):
    """Duplicate public publishes converge on one immutable SQLite version."""
    system = real_sqlite_market
    slug = "concurrent_publish_once"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "concurrent_publish_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)
    release_url, expected_sha256 = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"concurrent-release-v1"),
        tag="v1.0.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )
    expected_package_url = (
        f"https://github.com/neko/{repository}/releases/download/"
        f"v1.0.0/{slug}.neko-plugin"
    )

    responses = await asyncio.gather(
        *(
            system.client.post(
                f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
                headers=authorization(),
                json={"release_url": release_url, "channel": "stable"},
            )
            for _ in range(4)
        )
    )

    assert all(response.status_code < 500 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    assert sorted(response.status_code for response in responses) == [
        201,
        409,
        409,
        409,
    ]
    conflicts = [response for response in responses if response.status_code == 409]
    assert {response.json()["code"] for response in conflicts} == {
        "version_already_exists"
    }
    published = next(
        response.json() for response in responses if response.status_code == 201
    )
    assert published["version"] == "1.0.0"
    assert published["is_latest"] is True
    assert published["package_sha256"] == expected_sha256
    assert published["package_url"] == expected_package_url

    history = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    latest = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert history.status_code == latest.status_code == plugin.status_code == 200
    assert [item["id"] for item in history.json()] == [published["id"]]
    assert latest.json()["id"] == published["id"]
    assert latest.json()["package_sha256"] == expected_sha256
    assert latest.json()["package_url"] == expected_package_url
    assert plugin.json()["latest_version"]["version"] == "1.0.0"
    assert plugin.json()["latest_version"]["package_sha256"] == expected_sha256
    assert plugin.json()["latest_version"]["package_url"] == expected_package_url

    async with system.sessions() as database:
        versions = (
            await database.execute(
                select(Version).where(Version.plugin_id == plugin_id)
            )
        ).scalars().all()

    assert len(versions) == 1
    assert versions[0].version == "1.0.0"
    assert versions[0].channel == "stable"
    assert versions[0].is_latest is True
    assert versions[0].yanked_at is None
    assert versions[0].package_sha256 == expected_sha256
    assert versions[0].package_url == expected_package_url
    await assert_real_sqlite_is_healthy(system)


async def test_concurrent_anonymous_release_notifications_are_idempotent(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    mock_github_release,
):
    """Anonymous notifications converge on one version and successful result."""
    system = real_sqlite_market
    slug = "anonymous_publish_once"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "anonymous_publish_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"anonymous-concurrent-release"),
        tag="v1.0.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )

    responses = await asyncio.gather(
        *(
            system.client.post(
                "/api/v1/release-publications",
                json={"release_url": release_url},
            )
            for _ in range(5)
        )
    )

    assert sorted(response.status_code for response in responses) == [
        200,
        200,
        200,
        200,
        201,
    ]
    version_ids = {response.json()["version"]["id"] for response in responses}
    assert len(version_ids) == 1
    history = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    assert history.status_code == 200, history.text
    assert len(history.json()) == 1
    await assert_real_sqlite_is_healthy(system)


async def test_anonymous_publication_rechecks_approval_before_commit(
    gated_github_boundary,
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
):
    system = real_sqlite_market
    slug = "approval_changed_during_publish"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "approval_changed_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)
    payload_hash = "a" * 64
    asset = build_zip_with_metadata(
        b"approval-changed-release",
        payload_hash=payload_hash,
    )
    gate = _HeldReleaseResolveGate()
    release = _register_gated_release(
        gated_github_boundary,
        gate,
        asset_bytes=asset,
        payload_hash=payload_hash,
        tag="v1.0.0",
        owner="neko",
        repository=repository,
        asset_name=f"{slug}.neko-plugin",
        source_commit="a" * 40,
        workflow_run_id=12347,
        artifact_id=9003,
    )

    publish = asyncio.create_task(
        system.client.post(
            "/api/v1/release-publications",
            json={"release_url": release["release_url"]},
        )
    )
    await asyncio.wait_for(gate.arrived.wait(), timeout=5)
    async with system.sessions() as database:
        plugin = await database.get(Plugin, plugin_id)
        assert plugin is not None
        plugin.status = PluginStatus.DISABLED
        await database.commit()
    gate.release.set()

    response = await publish

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "release_repo_mismatch"
    managed = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/manage",
        headers=authorization(),
    )
    assert managed.status_code == 200, managed.text
    assert managed.json() == []
    await assert_real_sqlite_is_healthy(system)


async def test_anonymous_publication_rechecks_repository_before_commit(
    gated_github_boundary,
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
):
    system = real_sqlite_market
    slug = "repository_changed_during_publish"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "repository_changed_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)
    payload_hash = "b" * 64
    asset = build_zip_with_metadata(
        b"repository-changed-release",
        payload_hash=payload_hash,
    )
    gate = _HeldReleaseResolveGate()
    release = _register_gated_release(
        gated_github_boundary,
        gate,
        asset_bytes=asset,
        payload_hash=payload_hash,
        tag="v1.0.0",
        owner="neko",
        repository=repository,
        asset_name=f"{slug}.neko-plugin",
        source_commit="b" * 40,
        workflow_run_id=12348,
        artifact_id=9004,
    )

    publish = asyncio.create_task(
        system.client.post(
            "/api/v1/release-publications",
            json={"release_url": release["release_url"]},
        )
    )
    await asyncio.wait_for(gate.arrived.wait(), timeout=5)
    updated = await system.client.put(
        f"/api/v1/plugins/{plugin_id}",
        headers=authorization(),
        json={"repo_url": "https://github.com/neko/n.e.k.o_plugin_rebound"},
    )
    assert updated.status_code == 200, updated.text
    gate.release.set()

    response = await publish

    assert response.status_code == 400, response.text
    assert response.json()["code"] == "release_repo_mismatch"
    managed = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/manage",
        headers=authorization(),
    )
    assert managed.status_code == 200, managed.text
    assert managed.json() == []
    await assert_real_sqlite_is_healthy(system)


async def test_different_releases_concurrent_publish_preserves_both_and_one_latest(
    gated_github_boundary,
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
):
    """Distinct public publishes both persist and converge on the newest record."""
    system = real_sqlite_market
    slug = "concurrent_publish_distinct"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "concurrent_publish_distinct_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)

    async with system.sessions() as database:
        plugin_row = await database.get(Plugin, plugin_id)
    assert plugin_row is not None
    expected_publisher_id = plugin_row.author_id

    payload_hash_1_0 = "1" * 64
    payload_hash_1_1 = "2" * 64
    asset_1_0 = build_zip_with_metadata(
        b"concurrent-distinct-v1",
        payload_hash=payload_hash_1_0,
    )
    asset_1_1 = build_zip_with_metadata(
        b"concurrent-distinct-v2",
        payload_hash=payload_hash_1_1,
    )
    gate = _TwoReleaseResolveGate({"v1.0.0", "v1.1.0"})
    expected_1_0 = _register_gated_release(
        gated_github_boundary,
        gate,
        asset_bytes=asset_1_0,
        payload_hash=payload_hash_1_0,
        tag="v1.0.0",
        owner="neko",
        repository=repository,
        asset_name=f"{slug}.neko-plugin",
        source_commit="1" * 40,
        workflow_run_id=12346,
        artifact_id=9002,
    )
    expected_1_1 = _register_gated_release(
        gated_github_boundary,
        gate,
        asset_bytes=asset_1_1,
        payload_hash=payload_hash_1_1,
        tag="v1.1.0",
        owner="neko",
        repository=repository,
        asset_name=f"{slug}.neko-plugin",
        source_commit="2" * 40,
        workflow_run_id=12347,
        artifact_id=9003,
    )
    expected_1_0["published_by"] = expected_publisher_id
    expected_1_1["published_by"] = expected_publisher_id
    expected_frozen_facts = {
        "1.0.0": expected_1_0,
        "1.1.0": expected_1_1,
    }
    requested_releases = (
        ("1.0.0", str(expected_1_0["release_url"])),
        ("1.1.0", str(expected_1_1["release_url"])),
    )

    responses = await asyncio.gather(
        *(
            system.client.post(
                f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
                headers=authorization(),
                json={"release_url": release_url, "channel": "stable"},
            )
            for _version, release_url in requested_releases
        )
    )

    assert gate.released_arrivals is not None
    assert len(gate.released_arrivals) == 2
    assert set(gate.released_arrivals) == {"v1.0.0", "v1.1.0"}
    initial_evidence = [
        (response.status_code, response.text) for response in responses
    ]
    assert [response.status_code for response in responses] == [201, 201], (
        initial_evidence
    )
    for (requested_version, _release_url), response in zip(
        requested_releases,
        responses,
        strict=True,
    ):
        assert response.json()["version"] == requested_version, initial_evidence
        _assert_public_frozen_facts(
            response.json(),
            expected_frozen_facts[requested_version],
        )
    published_by_version = {
        response.json()["version"]: response.json()
        for response in responses
    }
    assert len(published_by_version) == len(responses), initial_evidence

    # Audit the original concurrent outcome through the public history projection.
    initial_history_response = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    assert initial_history_response.status_code == 200
    initial_history = initial_history_response.json()
    assert len(initial_history) == len(responses), initial_evidence
    assert {item["version"] for item in initial_history} == set(
        published_by_version
    )
    assert [item["id"] for item in initial_history if item["is_latest"]] == [
        initial_history[0]["id"]
    ]
    for item in initial_history:
        _assert_public_frozen_facts(
            item,
            expected_frozen_facts[item["version"]],
        )

    async with system.sessions() as database:
        initial_versions = (
            await database.execute(
                select(Version)
                .where(Version.plugin_id == plugin_id)
                .order_by(Version.created_at.desc(), Version.id.desc())
            )
        ).scalars().all()
        initial_notifications = (
            await database.execute(select(Notification).order_by(Notification.id))
        ).scalars().all()
    assert [version.id for version in initial_versions] == [
        item["id"] for item in initial_history
    ]
    for version in initial_versions:
        _assert_database_frozen_facts(
            version,
            expected_frozen_facts[version.version],
        )
    assert initial_notifications == []

    assert set(published_by_version) == {"1.0.0", "1.1.0"}
    for version, published in published_by_version.items():
        _assert_public_frozen_facts(
            published,
            expected_frozen_facts[version],
        )

    # Force the final audit through fresh SQLite connections.
    await system.engine.dispose()
    final_history_response = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    final_latest_response = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    final_plugin_response = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert (
        final_history_response.status_code
        == final_latest_response.status_code
        == final_plugin_response.status_code
        == 200
    )
    final_history = final_history_response.json()
    final_latest = final_latest_response.json()
    final_plugin = final_plugin_response.json()
    assert len(final_history) == 2
    final_history_by_version = {
        item["version"]: item for item in final_history
    }
    assert set(final_history_by_version) == {"1.0.0", "1.1.0"}
    for version, persisted in final_history_by_version.items():
        _assert_public_frozen_facts(
            persisted,
            expected_frozen_facts[version],
        )

    latest_id = final_latest["id"]
    assert [item["id"] for item in final_history if item["is_latest"]] == [
        latest_id
    ]
    # R3.13/R5.4 define latest by successful publication order
    # (created_at DESC, id DESC), not by comparing SemVer strings.
    assert latest_id == final_history[0]["id"]
    _assert_public_frozen_facts(
        final_latest,
        expected_frozen_facts[final_latest["version"]],
    )
    expected_latest = expected_frozen_facts[final_latest["version"]]
    assert final_plugin["latest_version"] == {
        "version": expected_latest["version"],
        "channel": expected_latest["channel"],
        "package_url": expected_latest["package_url"],
        "package_sha256": expected_latest["package_sha256"],
        "payload_hash": expected_latest["payload_hash"],
        "verification_status": expected_latest["verification_status"],
        "verification_summary": expected_latest["verification_summary"],
        "created_at": final_latest["created_at"],
    }

    async with system.sessions() as database:
        final_versions = (
            await database.execute(
                select(Version)
                .where(Version.plugin_id == plugin_id)
                .order_by(Version.created_at.desc(), Version.id.desc())
            )
        ).scalars().all()
        final_notifications = (
            await database.execute(select(Notification).order_by(Notification.id))
        ).scalars().all()

    assert [version.id for version in final_versions] == [
        item["id"] for item in final_history
    ]
    assert {version.version for version in final_versions} == {
        "1.0.0",
        "1.1.0",
    }
    assert [version.id for version in final_versions if version.is_latest] == [
        latest_id
    ]
    for version in final_versions:
        _assert_database_frozen_facts(
            version,
            expected_frozen_facts[version.version],
        )
    assert final_notifications == []
    await assert_real_sqlite_is_healthy(system)

async def test_latest_concurrent_yank_has_one_transition_notification_and_promotion(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    mock_github_release,
):
    """Concurrent public yanks make exactly one latest lifecycle transition."""
    system = real_sqlite_market
    slug = "concurrent_yank_once"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "concurrent_yank_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)

    release_1_0, sha256_1_0 = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"concurrent-yank-v1"),
        tag="v1.0.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )
    release_1_1, sha256_1_1 = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"concurrent-yank-v2"),
        tag="v1.1.0",
        owner="neko",
        repo=repository,
        asset_name=f"{slug}.neko-plugin",
    )
    version_1_0 = await _publish_release(
        system,
        plugin_id=plugin_id,
        release_url=release_1_0,
    )
    version_1_1 = await _publish_release(
        system,
        plugin_id=plugin_id,
        release_url=release_1_1,
    )
    latest_before = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    assert latest_before.status_code == 200
    assert latest_before.json()["id"] == version_1_1["id"]

    responses = await asyncio.gather(
        *(
            system.client.post(
                f"/api/v1/plugins/{plugin_id}/versions/"
                f"{version_1_1['id']}/yank",
                headers=authorization(),
                json={"reason": "Concurrent rollback of broken latest."},
            )
            for _ in range(4)
        )
    )

    assert all(response.status_code < 500 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    successful = [response for response in responses if response.status_code == 200]
    conflicts = [response for response in responses if response.status_code == 409]

    latest = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    plugin = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    history = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    assert latest.status_code == plugin.status_code == history.status_code == 200
    assert latest.json()["id"] == version_1_0["id"]
    assert latest.json()["package_sha256"] == sha256_1_0
    assert plugin.json()["latest_version"]["version"] == "1.0.0"
    assert plugin.json()["latest_version"]["package_sha256"] == sha256_1_0
    history_by_id = {item["id"]: item for item in history.json()}
    assert set(history_by_id) == {version_1_0["id"], version_1_1["id"]}
    assert history_by_id[version_1_0["id"]]["is_latest"] is True
    assert history_by_id[version_1_0["id"]]["yanked_at"] is None
    assert history_by_id[version_1_1["id"]]["is_latest"] is False
    assert history_by_id[version_1_1["id"]]["yanked_at"] is not None

    async with system.sessions() as database:
        versions = (
            await database.execute(
                select(Version)
                .where(Version.plugin_id == plugin_id)
                .order_by(Version.id)
            )
        ).scalars().all()
        notifications = (
            await database.execute(
                select(Notification).where(
                    Notification.type == "version.yanked",
                    Notification.target_url == f"/plugin/{plugin_id}?tab=versions",
                )
            )
        ).scalars().all()

    database_lifecycle = [
        (version.version, version.is_latest, version.yanked_at is not None)
        for version in versions
    ]
    evidence = {
        "http_statuses": [response.status_code for response in responses],
        "response_bodies": [response.json() for response in responses],
        "database_lifecycle": database_lifecycle,
        "notification_ids": [notification.id for notification in notifications],
        "notification_contents": [
            notification.content for notification in notifications
        ],
    }

    assert successful, evidence
    assert {response.status_code for response in responses} <= {200, 409}, evidence
    assert all(
        response.json()["code"] == "version_already_yanked"
        for response in conflicts
    ), evidence
    for response in successful:
        transition = response.json()
        assert transition["yanked"]["id"] == version_1_1["id"], evidence
        assert transition["yanked"]["is_latest"] is False, evidence
        assert transition["promoted"]["id"] == version_1_0["id"], evidence
        assert transition["promoted"]["is_latest"] is True, evidence
    assert database_lifecycle == [
        ("1.0.0", True, False),
        ("1.1.0", False, True),
    ], evidence
    assert versions[0].package_sha256 == sha256_1_0
    assert versions[1].package_sha256 == sha256_1_1
    assert all(
        notification.content == "Concurrent rollback of broken latest."
        for notification in notifications
    ), evidence
    await assert_real_sqlite_is_healthy(system)

    assert sorted(response.status_code for response in responses) == [
        200,
        409,
        409,
        409,
    ], evidence
    assert len(notifications) == 1, evidence


@pytest.mark.parametrize(
    "release_order",
    ["yank_first", "publish_first", "race"],
)
async def test_publish_new_version_crossed_with_yank_keeps_one_coherent_latest(
    release_order: str,
    gated_github_boundary,
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
):
    """Crossed public publish/yank requests preserve one coherent lifecycle."""
    system = real_sqlite_market
    slug = "publish_yank_crossed"
    repository = f"n.e.k.o_plugin_{slug}"
    await create_draft(system, "publish_yank_crossed_owner")
    plugin_id = await seed_approved_plugin(system, slug=slug)

    async with system.sessions() as database:
        plugin_row = await database.get(Plugin, plugin_id)
    assert plugin_row is not None
    expected_publisher_id = plugin_row.author_id

    frozen_fields = (
        "version",
        "channel",
        "release_url",
        "release_tag",
        "download_url",
        "package_url",
        "package_sha256",
        "payload_hash",
        "source_commit",
        "source_repo_url",
        "published_by",
        "verification_status",
        "verification_summary",
    )

    async def register_and_publish(
        *,
        tag: str,
        payload_hash: str,
        payload: bytes,
        source_commit: str,
        workflow_run_id: int,
        artifact_id: int,
    ) -> tuple[dict, dict[str, object]]:
        release_gate = _TwoReleaseResolveGate({tag})
        expected = _register_gated_release(
            gated_github_boundary,
            release_gate,
            asset_bytes=build_zip_with_metadata(
                payload,
                payload_hash=payload_hash,
            ),
            payload_hash=payload_hash,
            tag=tag,
            owner="neko",
            repository=repository,
            asset_name=f"{slug}.neko-plugin",
            source_commit=source_commit,
            workflow_run_id=workflow_run_id,
            artifact_id=artifact_id,
        )
        expected["published_by"] = expected_publisher_id
        published = await _publish_release(
            system,
            plugin_id=plugin_id,
            release_url=str(expected["release_url"]),
        )
        frozen = {field: expected[field] for field in frozen_fields}
        _assert_public_frozen_facts(published, frozen)
        return published, frozen

    version_1_0, frozen_1_0 = await register_and_publish(
        tag="v1.0.0",
        payload_hash="a" * 64,
        payload=b"publish-yank-v1",
        source_commit="1" * 40,
        workflow_run_id=12348,
        artifact_id=9004,
    )
    version_1_1, frozen_1_1 = await register_and_publish(
        tag="v1.1.0",
        payload_hash="b" * 64,
        payload=b"publish-yank-v2",
        source_commit="2" * 40,
        workflow_run_id=12349,
        artifact_id=9005,
    )
    latest_before = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    assert latest_before.status_code == 200
    assert latest_before.json()["id"] == version_1_1["id"]

    yank_path = (
        f"/api/v1/plugins/{plugin_id}/versions/{version_1_1['id']}/yank"
    )
    overlap_gate = _PublishYankArrivalGate(
        tag="v1.2.0",
        yank_path=yank_path,
        release_order=release_order,
    )
    expected_1_2 = _register_gated_release(
        gated_github_boundary,
        overlap_gate,
        asset_bytes=build_zip_with_metadata(
            b"publish-yank-v3",
            payload_hash="c" * 64,
        ),
        payload_hash="c" * 64,
        tag="v1.2.0",
        owner="neko",
        repository=repository,
        asset_name=f"{slug}.neko-plugin",
        source_commit="3" * 40,
        workflow_run_id=12350,
        artifact_id=9006,
    )
    expected_1_2["published_by"] = expected_publisher_id
    frozen_1_2 = {field: expected_1_2[field] for field in frozen_fields}

    request_hooks = system.client.event_hooks.setdefault("request", [])
    request_hooks.append(overlap_gate.observe_request)

    async def publish_crossed() -> httpx.Response:
        try:
            return await system.client.post(
                f"/api/v1/plugins/{plugin_id}/versions/publish-from-release",
                headers=authorization(),
                json={
                    "release_url": expected_1_2["release_url"],
                    "channel": "stable",
                },
            )
        finally:
            overlap_gate.mark_completed("publish")

    async def yank_crossed() -> httpx.Response:
        try:
            return await system.client.post(
                yank_path,
                headers=authorization(),
                json={"reason": "Withdraw crossed v1.1 release."},
            )
        finally:
            overlap_gate.mark_completed("yank")

    try:
        publish_response, yank_response = await asyncio.gather(
            publish_crossed(),
            yank_crossed(),
        )
    finally:
        request_hooks.remove(overlap_gate.observe_request)

    assert overlap_gate.external_arrivals == ["v1.2.0"]
    assert overlap_gate.request_arrivals == [yank_path]
    assert overlap_gate.released_arrivals == ("v1.2.0", yank_path)
    if release_order == "yank_first":
        assert overlap_gate.completion_order == ["yank", "publish"]
    elif release_order == "publish_first":
        assert overlap_gate.completion_order == ["publish", "yank"]
    else:
        assert set(overlap_gate.completion_order) == {"publish", "yank"}
    response_evidence = {
        "publish": (publish_response.status_code, publish_response.text),
        "yank": (yank_response.status_code, yank_response.text),
    }
    assert publish_response.status_code == 201, response_evidence
    assert yank_response.status_code == 200, response_evidence

    published_1_2 = publish_response.json()
    yank_transition = yank_response.json()
    _assert_public_frozen_facts(published_1_2, frozen_1_2)
    assert published_1_2["is_latest"] is True
    assert published_1_2["yanked_at"] is None
    assert yank_transition["yanked"]["id"] == version_1_1["id"]
    assert yank_transition["yanked"]["is_latest"] is False
    assert yank_transition["yanked"]["yanked_at"] is not None
    _assert_public_frozen_facts(yank_transition["yanked"], frozen_1_1)
    promoted = yank_transition["promoted"]
    if promoted is not None:
        promoted_frozen_facts = {
            version_1_0["id"]: frozen_1_0,
            published_1_2["id"]: frozen_1_2,
        }
        assert promoted["id"] in promoted_frozen_facts, yank_transition
        _assert_public_frozen_facts(
            promoted,
            promoted_frozen_facts[promoted["id"]],
        )
        assert promoted["is_latest"] is True
    if release_order == "yank_first":
        assert promoted is not None
        assert promoted["id"] == version_1_0["id"]
    elif release_order == "publish_first":
        assert promoted is None

    # Every final observation must cross a newly opened SQLite connection.
    await system.engine.dispose()
    history_response = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions?include_yanked=true"
    )
    latest_response = await system.client.get(
        f"/api/v1/plugins/{plugin_id}/versions/latest"
    )
    plugin_response = await system.client.get(f"/api/v1/plugins/{plugin_id}")
    assert (
        history_response.status_code
        == latest_response.status_code
        == plugin_response.status_code
        == 200
    )
    history = history_response.json()
    latest = latest_response.json()
    plugin = plugin_response.json()
    history_by_version = {item["version"]: item for item in history}
    assert len(history) == 3
    assert set(history_by_version) == {"1.0.0", "1.1.0", "1.2.0"}
    assert history_by_version["1.0.0"]["is_latest"] is False
    assert history_by_version["1.0.0"]["yanked_at"] is None
    assert history_by_version["1.1.0"]["is_latest"] is False
    assert history_by_version["1.1.0"]["yanked_at"] is not None
    assert history_by_version["1.2.0"]["is_latest"] is True
    assert history_by_version["1.2.0"]["yanked_at"] is None
    frozen_by_version = {
        "1.0.0": frozen_1_0,
        "1.1.0": frozen_1_1,
        "1.2.0": frozen_1_2,
    }
    for version, persisted in history_by_version.items():
        _assert_public_frozen_facts(
            persisted,
            frozen_by_version[version],
        )
    assert latest["id"] == published_1_2["id"]
    _assert_public_frozen_facts(latest, frozen_1_2)
    assert plugin["latest_version"] == {
        "version": "1.2.0",
        "channel": "stable",
        "package_url": frozen_1_2["package_url"],
        "package_sha256": frozen_1_2["package_sha256"],
        "payload_hash": frozen_1_2["payload_hash"],
        "verification_status": frozen_1_2["verification_status"],
        "verification_summary": frozen_1_2["verification_summary"],
        "created_at": latest["created_at"],
    }

    async with system.sessions() as database:
        versions = (
            await database.execute(
                select(Version)
                .where(Version.plugin_id == plugin_id)
                .order_by(Version.id)
            )
        ).scalars().all()
        notifications = (
            await database.execute(select(Notification).order_by(Notification.id))
        ).scalars().all()

    assert [version.version for version in versions] == [
        "1.0.0",
        "1.1.0",
        "1.2.0",
    ]
    assert [version.version for version in versions if version.is_latest] == [
        "1.2.0"
    ]
    assert [version.version for version in versions if version.yanked_at] == [
        "1.1.0"
    ]
    for version in versions:
        _assert_database_frozen_facts(
            version,
            frozen_by_version[version.version],
        )

    expected_notification_count = 1 if promoted is not None else 0
    assert len(notifications) == expected_notification_count, {
        "transition": yank_transition,
        "notifications": [
            (item.id, item.type, item.content, item.target_url)
            for item in notifications
        ],
    }
    for notification in notifications:
        assert notification.user_id == expected_publisher_id
        assert notification.type == "version.yanked"
        assert notification.content == "Withdraw crossed v1.1 release."
        assert notification.target_url == f"/plugin/{plugin_id}?tab=versions"
    await assert_real_sqlite_is_healthy(system)
