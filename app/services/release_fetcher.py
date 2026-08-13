"""Resolve GitHub Releases into immutable Market version facts.

Market trusts GitHub's package asset digest and, when present, validates the
bounded `market-evidence.json` produced by the standard release workflow. A
legacy release without evidence remains publishable as explicitly unverified.
Market never downloads the plugin package itself. Network failures retry once.

设计文档：
`Plugin Market (Backend + Frontend)/.kiro/specs/market-version-management/design.md`
§"Release_Fetcher" 节。
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import zipfile
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, unquote

import httpx

from app.core.config import settings
from app.errors.version_errors import ReleaseFetchError
from app.utils.plugin_validator import parse_github_repository

GITHUB_API_BASE = "https://api.github.com"
MAX_EVIDENCE_BYTES = 64 * 1024
MAX_ACTION_EVIDENCE_ARTIFACT_BYTES = 128 * 1024
DEFAULT_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
RETRY_BACKOFF_SECONDS = 0.5
ALLOWED_ASSET_SUFFIXES = (".neko-plugin", ".neko-bundle")
STANDARD_RELEASE_WORKFLOW = (
    "Project-N-E-K-O/N.E.K.O/.github/workflows/plugin-market-release.yml@"
)

_RELEASE_URL_TAG_RE = re.compile(
    r"^https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/releases/tag/(?P<tag>[^/?#]+)/?$",
    re.IGNORECASE,
)
_RELEASE_URL_ID_RE = re.compile(
    r"^https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/releases/(?P<rid>\d+)/?$",
    re.IGNORECASE,
)
_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-fA-F]{64}$")



@dataclass(frozen=True)
class ResolvedRelease:
    """`ReleaseFetcher.fetch_and_resolve` 的成功返回值。

    所有字段都是后端从 GitHub 抓取并校验后的事实，写入 Version 表后视为
    `Frozen_Fact`，不允许通过任何 PATCH 接口修改。
    """

    package_url: str  # asset 的 browser_download_url
    package_sha256: str  # 64 字符 lowercase hex
    payload_hash: str | None  # metadata.toml [payload].hash，缺失/非法为 None
    release_tag: str  # 已去除前导 v/V，例如 "1.2.0"
    release_url_canonical: str  # release HTML 页 URL
    source_commit: str | None  # evidence/metadata 可确认时的 40 字符 commit sha
    asset_filename: str
    asset_bytes_size: int
    verification_status: Literal["passed", "unverified"]
    verification_summary: str


@dataclass(frozen=True)
class GitHubReleaseReference:
    owner: str
    repository: str
    tag: str | None
    release_id: str | None

    @property
    def normalized_tag_url(self) -> str | None:
        """Return one stable identity for tag URLs; IDs deliberately opt out."""
        if self.tag is None:
            return None
        normalized_tag = quote(unquote(self.tag), safe="")
        return (
            f"https://github.com/{self.owner}/{self.repository}/"
            f"releases/tag/{normalized_tag}"
        )


def _parse_repo_path(url: str) -> tuple[str, str]:
    """从 GitHub 仓库 URL 抠出 (owner, repo)，统一小写返回。"""
    try:
        repository = parse_github_repository(url)
    except ValueError as error:
        raise ReleaseFetchError(
            "release_repo_mismatch", f"非标准 GitHub 仓库 URL: {url}"
        ) from error
    return repository.comparison_key


def parse_release_url(url: str) -> GitHubReleaseReference:
    """从 release_url 抠出 GitHub release 引用。

    `tag` 与 `release_id` 至少有一个非 None。
    """
    if m := _RELEASE_URL_TAG_RE.match(url):
        return GitHubReleaseReference(
            owner=m["owner"].lower(),
            repository=m["repo"].lower(),
            tag=m["tag"],
            release_id=None,
        )
    if m := _RELEASE_URL_ID_RE.match(url):
        return GitHubReleaseReference(
            owner=m["owner"].lower(),
            repository=m["repo"].lower(),
            tag=None,
            release_id=m["rid"],
        )
    raise ReleaseFetchError(
        "release_repo_mismatch",
        f"release_url 必须是 https://github.com/<o>/<r>/releases/tag/<tag> 或 /releases/<id>: {url}",
    )


def parse_release_reference(
    *,
    release_url: str,
    plugin_repo_url: str,
) -> GitHubReleaseReference:
    """Parse a release URL and verify that it belongs to the plugin repo."""
    reference = parse_release_url(release_url)
    plugin_owner, plugin_repo = _parse_repo_path(plugin_repo_url)

    if (
        reference.owner != plugin_owner
        or reference.repository != plugin_repo
    ):
        raise ReleaseFetchError(
            "release_repo_mismatch",
            "GitHub release 不属于此插件的仓库",
        )
    return reference


def normalize_release_tag(tag: str) -> str:
    """Normalize a GitHub release tag to the persisted Market version key."""
    return re.sub(r"^[vV]", "", tag)



class ReleaseFetcher:
    """Resolve GitHub release metadata without downloading plugin packages.

    构造参数:
        http_client_factory: 注入自定义 httpx.AsyncClient 工厂（测试用）。
            默认 `lambda: httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, follow_redirects=True)`。
        github_token: 优先使用此 token，否则从 settings.GITHUB_TOKEN 取。
    """

    def __init__(
        self,
        *,
        http_client_factory=None,
        github_token: str | None = None,
    ) -> None:
        self._client_factory = http_client_factory or self._default_client_factory
        self._token = github_token or getattr(settings, "GITHUB_TOKEN", None)

    @staticmethod
    def _default_client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            follow_redirects=True,
        )

    def _api_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "N.E.KO-Plugin-Market",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"token {self._token}"
        return headers

    def _asset_headers(self) -> dict[str, str]:
        # Keep the bounded evidence response identical to the GitHub asset bytes.
        headers = {
            "Accept": "application/octet-stream",
            "User-Agent": "N.E.KO-Plugin-Market",
            "Accept-Encoding": "identity",
        }
        if self._token:
            headers["Authorization"] = f"token {self._token}"
        return headers


    async def fetch_and_resolve(
        self,
        *,
        release_url: str,
        plugin_repo_url: str,
        expected_plugin_id: str,
    ) -> ResolvedRelease:
        """Resolve a release from GitHub metadata and optional Action evidence.

        The package itself is never downloaded by Market.
        """
        reference = parse_release_reference(
            release_url=release_url,
            plugin_repo_url=plugin_repo_url,
        )

        async with self._client_factory() as client:
            release_data = await self._fetch_release_metadata(
                client,
                owner=reference.owner,
                repo=reference.repository,
                tag=reference.tag,
                release_id=reference.release_id,
            )
            asset = self._pick_asset(release_data)
            evidence_asset = self._pick_evidence_asset(release_data)
            if evidence_asset is not None:
                evidence = await self._download_evidence(
                    client,
                    asset_url=evidence_asset["browser_download_url"],
                )
                resolved_evidence = self._validate_release_evidence(
                    evidence,
                    asset=asset,
                    release_tag=str(release_data.get("tag_name") or ""),
                    expected_plugin_id=expected_plugin_id,
                )
                await self._validate_release_workflow_run(
                    client,
                    owner=reference.owner,
                    repo=reference.repository,
                    evidence=evidence,
                    release_tag=str(release_data.get("tag_name") or ""),
                )
                action_evidence = await self._download_run_evidence(
                    client,
                    owner=reference.owner,
                    repo=reference.repository,
                    run_id=evidence["workflow_run_id"],
                    expected_plugin_id=expected_plugin_id,
                )
                if action_evidence != evidence:
                    raise ReleaseFetchError(
                        "release_publish_failed",
                        "Release evidence 与可信 Actions artifact 不一致",
                    )
                verification_status = "passed"
                verification_summary = "标准 GitHub Actions 发布证据已通过校验"
            else:
                resolved_evidence = self._resolve_legacy_release(
                    release_data=release_data,
                    asset=asset,
                    expected_plugin_id=expected_plugin_id,
                )
                verification_status = "unverified"
                verification_summary = (
                    "未提供标准 GitHub Actions 发布证据；"
                    "已按 GitHub Release 元数据降级发布"
                )

        release_tag_clean = normalize_release_tag(
            str(release_data.get("tag_name") or "")
        )
        if not release_tag_clean:
            raise ReleaseFetchError(
                "release_publish_failed", "release 缺少 tag_name 字段"
            )

        return ResolvedRelease(
            package_url=asset["browser_download_url"],
            package_sha256=resolved_evidence["package_sha256"],
            payload_hash=resolved_evidence["payload_hash"],
            release_tag=release_tag_clean,
            release_url_canonical=str(
                release_data.get("html_url") or release_url
            ),
            source_commit=resolved_evidence["source_commit"],
            asset_filename=str(asset.get("name") or ""),
            asset_bytes_size=int(asset.get("size") or 0),
            verification_status=verification_status,
            verification_summary=verification_summary,
        )


    async def _fetch_release_metadata(
        self,
        client: httpx.AsyncClient,
        *,
        owner: str,
        repo: str,
        tag: str | None,
        release_id: str | None,
    ) -> dict:
        """GET /releases/tags/{tag} 或 /releases/{id}。404 视为致命错误。"""
        if tag is not None:
            url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/releases/tags/{tag}"
        else:
            url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/releases/{release_id}"

        resp = await self._request_with_retry(client, "GET", url, headers=self._api_headers())
        if resp.status_code == 404:
            raise ReleaseFetchError(
                "release_publish_failed", "GitHub release 不存在"
            )
        if resp.status_code >= 400:
            raise ReleaseFetchError(
                "release_publish_failed",
                f"GitHub release 接口返回 {resp.status_code}",
            )
        return resp.json()

    @staticmethod
    def _pick_asset(release_data: dict) -> dict:
        """选 release.assets 中第一个 .neko-plugin / .neko-bundle 资产。"""
        assets = release_data.get("assets") or []
        for asset in assets:
            name = str(asset.get("name") or "").lower()
            if any(name.endswith(suffix) for suffix in ALLOWED_ASSET_SUFFIXES):
                if asset.get("browser_download_url"):
                    return asset
        raise ReleaseFetchError(
            "release_asset_not_found",
            "未在此 release 中找到 .neko-plugin / .neko-bundle 资产",
        )

    @staticmethod
    def _pick_evidence_asset(release_data: dict) -> dict | None:
        for asset in release_data.get("assets") or []:
            if str(asset.get("name") or "") == "market-evidence.json":
                size = asset.get("size")
                if (
                    not asset.get("browser_download_url")
                    or not isinstance(size, int)
                    or size < 1
                    or size > MAX_EVIDENCE_BYTES
                ):
                    raise ReleaseFetchError(
                        "release_publish_failed",
                        "market-evidence.json 大小无效",
                    )
                return asset
        return None

    @staticmethod
    def _resolve_legacy_release(
        *,
        release_data: dict,
        asset: dict,
        expected_plugin_id: str,
    ) -> dict[str, str | None]:
        asset_name = str(asset.get("name") or "")
        asset_plugin_id = re.sub(
            r"\.(?:neko-plugin|neko-bundle)$",
            "",
            asset_name,
        )
        github_digest = str(asset.get("digest") or "").lower()
        package_sha = github_digest.removeprefix("sha256:")
        size = asset.get("size")
        if (
            asset_plugin_id != expected_plugin_id
            or not _SHA64_RE.fullmatch(package_sha)
            or package_sha == "0" * 64
            or not isinstance(size, int)
            or size < 1
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "旧版 release 资产缺少可信 GitHub digest 或与插件标识不匹配",
            )
        target_commitish = str(release_data.get("target_commitish") or "").lower()
        return {
            "package_sha256": package_sha,
            "payload_hash": None,
            "source_commit": (
                target_commitish if _SHA40_RE.fullmatch(target_commitish) else None
            ),
        }

    async def _download_evidence(
        self,
        client: httpx.AsyncClient,
        *,
        asset_url: str,
    ) -> dict:
        response = await self._request_with_retry(
            client,
            "GET",
            asset_url,
            headers=self._asset_headers(),
        )
        if response.status_code >= 400 or len(response.content) > MAX_EVIDENCE_BYTES:
            raise ReleaseFetchError(
                "release_publish_failed",
                "无法读取 market-evidence.json",
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ReleaseFetchError(
                "release_publish_failed",
                "market-evidence.json 格式无效",
            ) from error
        if not isinstance(payload, dict):
            raise ReleaseFetchError(
                "release_publish_failed",
                "market-evidence.json 格式无效",
            )
        return payload

    @staticmethod
    def _validate_release_evidence(
        evidence: dict,
        *,
        asset: dict,
        release_tag: str,
        expected_plugin_id: str,
    ) -> dict[str, str | None]:
        package = evidence.get("package")
        if (
            evidence.get("schema_version") != 1
            or evidence.get("mode") != "release"
            or evidence.get("ref_type") != "tag"
            or str(evidence.get("ref_name") or "") != release_tag
            or not isinstance(evidence.get("workflow_run_id"), int)
            or not isinstance(package, dict)
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "market-evidence.json 契约无效",
            )
        source_commit = str(evidence.get("source_commit") or "").lower()
        package_sha = str(package.get("sha256") or "").lower()
        github_digest = str(asset.get("digest") or "").lower()
        expected_version = re.sub(r"^[vV]", "", release_tag)
        payload_hash = package.get("payload_hash")
        if (
            not _SHA40_RE.fullmatch(source_commit)
            or not _SHA64_RE.fullmatch(package_sha)
            or github_digest != f"sha256:{package_sha}"
            or str(package.get("name") or "") != str(asset.get("name") or "")
            or str(evidence.get("plugin_id") or "")
            != expected_plugin_id
            or re.sub(r"\.(?:neko-plugin|neko-bundle)$", "", str(asset.get("name") or ""))
            != expected_plugin_id
            or package.get("size") != asset.get("size")
            or str(evidence.get("version") or "") != expected_version
            or (payload_hash is not None and not _SHA64_RE.fullmatch(str(payload_hash)))
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "market-evidence.json 与 GitHub release 资产不匹配",
            )
        return {
            "package_sha256": package_sha,
            "payload_hash": str(payload_hash) if payload_hash is not None else None,
            "source_commit": source_commit,
        }

    async def _validate_release_workflow_run(
        self,
        client: httpx.AsyncClient,
        *,
        owner: str,
        repo: str,
        evidence: dict,
        release_tag: str,
    ) -> None:
        run_id = evidence["workflow_run_id"]
        url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/actions/runs/{run_id}"
        response = await self._request_with_retry(
            client,
            "GET",
            url,
            headers=self._api_headers(),
        )
        if response.status_code >= 400:
            raise ReleaseFetchError(
                "release_publish_failed",
                "无法核验生成 release 的 GitHub Actions run",
            )
        run = response.json()
        event = run.get("event")
        referenced = run.get("referenced_workflows") or []
        verifier = next(
            (
                workflow
                for workflow in referenced
                if str(workflow.get("path") or "").startswith(
                    STANDARD_RELEASE_WORKFLOW
                )
                and _SHA40_RE.fullmatch(str(workflow.get("sha") or ""))
            ),
            None,
        )
        if (
            run.get("status") != "completed"
            or run.get("conclusion") != "success"
            or event not in {"push", "workflow_dispatch"}
            or (
                event == "workflow_dispatch"
                and str(run.get("head_branch") or "") != release_tag
            )
            or not str(run.get("path") or "").startswith(
                ".github/workflows/release.yml"
            )
            or str(run.get("head_sha") or "").lower()
            != str(evidence.get("source_commit") or "").lower()
            or verifier is None
            or evidence.get("neko_repository") != "Project-N-E-K-O/N.E.K.O"
            or str(evidence.get("neko_commit") or "").lower()
            != str(verifier.get("sha") or "").lower()
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "market-evidence.json 未绑定标准 N.E.K.O release workflow",
            )

    async def _download_run_evidence(
        self,
        client: httpx.AsyncClient,
        *,
        owner: str,
        repo: str,
        run_id: int,
        expected_plugin_id: str,
    ) -> dict:
        artifacts_url = (
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/actions/runs/{run_id}/artifacts"
        )
        response = await self._request_with_retry(
            client,
            "GET",
            artifacts_url,
            headers=self._api_headers(),
            params={"per_page": "100"},
        )
        if response.status_code >= 400:
            raise ReleaseFetchError(
                "release_publish_failed",
                "无法读取可信 Actions artifact",
            )
        try:
            artifact_payload = response.json()
            artifacts = artifact_payload.get("artifacts")
            total_count = artifact_payload.get("total_count")
        except (ValueError, AttributeError) as error:
            raise ReleaseFetchError(
                "release_publish_failed",
                "Actions artifact 元数据无效",
            ) from error
        if (
            not isinstance(artifacts, list)
            or not isinstance(total_count, int)
            or total_count != len(artifacts)
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "Actions artifact 元数据不完整",
            )
        expected_name = f"{expected_plugin_id}-market-evidence"
        matches = [
            artifact
            for artifact in artifacts
            if isinstance(artifact, dict) and artifact.get("name") == expected_name
        ]
        if len(matches) != 1:
            raise ReleaseFetchError(
                "release_publish_failed",
                "可信 Actions artifact 缺失或不唯一",
            )
        artifact = matches[0]
        artifact_id = artifact.get("id")
        artifact_size = artifact.get("size_in_bytes")
        if (
            artifact.get("expired") is not False
            or not isinstance(artifact_id, int)
            or artifact_id < 1
            or not isinstance(artifact_size, int)
            or artifact_size < 1
            or artifact_size > MAX_ACTION_EVIDENCE_ARTIFACT_BYTES
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "可信 Actions artifact 已过期或大小无效",
            )

        download_url = (
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/actions/artifacts/{artifact_id}/zip"
        )
        archive_response = await self._request_with_retry(
            client,
            "GET",
            download_url,
            headers=self._api_headers(),
        )
        archive_bytes = archive_response.content
        if (
            archive_response.status_code >= 400
            or len(archive_bytes) > MAX_ACTION_EVIDENCE_ARTIFACT_BYTES
        ):
            raise ReleaseFetchError(
                "release_publish_failed",
                "无法下载可信 Actions artifact",
            )
        try:
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                files = [item for item in archive.infolist() if not item.is_dir()]
                if (
                    len(files) != 1
                    or files[0].filename != "market-evidence.json"
                    or files[0].file_size < 1
                    or files[0].file_size > MAX_EVIDENCE_BYTES
                ):
                    raise ReleaseFetchError(
                        "release_publish_failed",
                        "可信 Actions artifact 内容无效",
                    )
                evidence_bytes = archive.read(files[0])
            evidence = json.loads(evidence_bytes)
        except ReleaseFetchError:
            raise
        except (
            json.JSONDecodeError,
            UnicodeDecodeError,
            ValueError,
            zipfile.BadZipFile,
        ) as error:
            raise ReleaseFetchError(
                "release_publish_failed",
                "可信 Actions artifact 内容无效",
            ) from error
        if not isinstance(evidence, dict):
            raise ReleaseFetchError(
                "release_publish_failed",
                "可信 Actions artifact 内容无效",
            )
        return evidence


    async def _request_with_retry(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        """对幂等的 GitHub API GET 请求重试一次（5xx / 429 / 网络错误）。"""
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = await client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                )
                if resp.status_code in (429,) or resp.status_code >= 500:
                    if attempt == 0:
                        await asyncio.sleep(RETRY_BACKOFF_SECONDS)
                        continue
                return resp
            except (
                httpx.ConnectError,
                httpx.ReadTimeout,
                httpx.RemoteProtocolError,
            ) as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(RETRY_BACKOFF_SECONDS)
                    continue
                break
        raise ReleaseFetchError(
            "release_publish_failed",
            f"GitHub API 不可达: {last_exc!s}" if last_exc else "GitHub API 不可达",
        )

__all__ = [
    "ALLOWED_ASSET_SUFFIXES",
    "GitHubReleaseReference",
    "ReleaseFetcher",
    "ResolvedRelease",
    "parse_release_reference",
    "parse_release_url",
]
