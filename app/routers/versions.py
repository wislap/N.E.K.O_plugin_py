"""版本管理 HTTP 路由（重构后）。

版本公开读取与受保护管理使用不同端点：
- `POST /release-publications` 匿名通知并严格发布标准 GitHub Release
- `POST /plugins/{id}/versions/publish-from-release` 作者发版
- `POST /plugins/{id}/versions/{version_id}/yank` 撤回
- `GET /plugins/{id}/versions` 公开列表（仅公开插件）
- `GET /plugins/{id}/versions/latest` 公开最新版本（仅公开插件）
- `GET /plugins/{id}/versions/manage` 作者/管理员列表（含非公开插件）
- `GET /plugins/{id}/versions/release-candidates` 作者/管理员候选发布版本

旧的 `POST /versions`（手填 sha256）/ `DELETE /versions/{id}` 已删除；
任何对它们的调用 FastAPI 自动返 404 / 405（spec R8）。
"""

from __future__ import annotations
from app.i18n import tr

from typing import List, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import require_verified_user
from app.errors.version_errors import ReleaseFetchError, VersionDomainError
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.schemas.version import (
    Version as VersionSchema,
    ReleasePublicationRequest,
    ReleasePublicationResponse,
    VersionReleaseCandidate,
    VersionPublishRequest,
    VersionYankRequest,
    VersionYankResponse,
)
from app.services.plugin_service import PluginService
from app.services.transactions import end_read_transaction_before_io
from app.services.version_service import VersionService
from app.services.release_fetcher import parse_release_reference, parse_release_url
from app.services.github_read_router import GitHubReadUnavailable, github_read_router
from app.utils.plugin_validator import parse_github_repository

router = APIRouter()


async def _ensure_plugin(db: AsyncSession, plugin_id: int) -> Plugin:
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.signature_service.pluginDoesNotExist'),
        )
    return plugin


async def _ensure_public_plugin(db: AsyncSession, plugin_id: int) -> Plugin:
    plugin = await _ensure_plugin(db, plugin_id)
    if plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.signature_service.pluginDoesNotExist'),
        )
    return plugin


def _ensure_can_manage_versions(plugin: Plugin, actor: User) -> None:
    if actor.id == plugin.author_id or actor.has_permission("plugin:manage"):
        return
    raise VersionDomainError("forbidden", "没有权限管理此插件的版本")


def _parse_github_repo(repo_url: str | None) -> tuple[str, str]:
    if not repo_url:
        raise VersionDomainError("release_repo_mismatch", "插件未配置 GitHub 仓库地址")
    try:
        repository = parse_github_repository(repo_url)
    except ValueError as error:
        raise VersionDomainError("release_repo_mismatch", str(error)) from error
    return repository.owner, repository.repository


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "N.E.KO-Plugin-Market",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"token {settings.GITHUB_TOKEN}"
    return headers


def _is_release_candidate_payload(payload: object) -> bool:
    if not isinstance(payload, list):
        return False
    for item in payload:
        if not isinstance(item, dict):
            return False
        assets = item.get("assets")
        if assets is not None and (
            not isinstance(assets, list)
            or not all(isinstance(asset, dict) for asset in assets)
        ):
            return False
    return True


async def _find_publication_plugin(
    db: AsyncSession,
    release_url: str,
) -> Plugin:
    reference = parse_release_url(release_url)
    if reference.tag is None:
        raise VersionDomainError(
            "release_repo_mismatch",
            "自动发布只接受 GitHub tag Release URL",
        )
    repository_url = (
        f"https://github.com/{reference.owner}/{reference.repository}"
    )
    repository_url_candidates = (
        repository_url,
        f"{repository_url}.git",
    )
    plugins = list(
        (
            await db.execute(
                select(Plugin).where(
                    Plugin.status == PluginStatus.APPROVED,
                    func.rtrim(func.lower(Plugin.repo_url), "/").in_(
                        repository_url_candidates
                    ),
                )
            )
        ).scalars()
    )
    matches: list[Plugin] = []
    for plugin in plugins:
        try:
            parse_release_reference(
                release_url=release_url,
                plugin_repo_url=plugin.repo_url,
            )
        except ReleaseFetchError:
            continue
        matches.append(plugin)
    if len(matches) != 1:
        raise VersionDomainError(
            "release_repo_mismatch",
            "GitHub release 未绑定到唯一的已通过插件",
        )
    return matches[0]


@router.post(
    "/release-publications",
    response_model=ReleasePublicationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def publish_verified_release(
    body: ReleasePublicationRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Verify and publish a release from an approved repository."""
    plugin = await _find_publication_plugin(db, body.release_url)
    version, already_published = await VersionService.publish_verified_release(
        db,
        plugin=plugin,
        release_url=body.release_url,
    )
    if already_published:
        response.status_code = status.HTTP_200_OK
    return {
        "status": "already_published" if already_published else "published",
        "version": version,
    }


@router.get(
    "/plugins/{plugin_id}/versions",
    response_model=List[VersionSchema],
)
async def list_plugin_versions(
    plugin_id: int,
    channel: Optional[Literal["stable", "beta"]] = Query(
        default=None, description="按渠道过滤；不传返回所有渠道"
    ),
    include_yanked: bool = Query(
        default=False, description="是否包含已撤回版本，默认 false"
    ),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _ensure_public_plugin(db, plugin_id)
    return await VersionService.list_versions(
        db,
        plugin.id,
        channel=channel,
        include_yanked=include_yanked,
    )


@router.get(
    "/plugins/{plugin_id}/versions/manage",
    response_model=List[VersionSchema],
)
async def list_plugin_versions_for_management(
    plugin_id: int,
    channel: Optional[Literal["stable", "beta"]] = Query(default=None),
    include_yanked: bool = Query(default=True),
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    """作者或管理员读取版本管理数据，包括非公开插件。"""
    plugin = await _ensure_plugin(db, plugin_id)
    _ensure_can_manage_versions(plugin, current_user)
    return await VersionService.list_versions(
        db,
        plugin.id,
        channel=channel,
        include_yanked=include_yanked,
    )


@router.get(
    "/plugins/{plugin_id}/versions/release-candidates",
    response_model=List[VersionReleaseCandidate],
)
async def list_release_candidates(
    plugin_id: int,
    limit: int = Query(default=10, ge=1, le=30),
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    """列出插件 GitHub 仓库最近的 releases，用于前端自动填充发版 URL。"""
    plugin = await _ensure_plugin(db, plugin_id)
    _ensure_can_manage_versions(plugin, current_user)
    owner, repo = _parse_github_repo(plugin.repo_url)
    actor_id = current_user.id
    actor_can_manage_all = current_user.has_permission("plugin:manage")
    await end_read_transaction_before_io(db)
    try:
        response = await github_read_router.get(
            f"/repos/{owner}/{repo}/releases",
            headers=_github_headers(),
            params={"per_page": limit},
            expected_json_type=list,
            json_validator=_is_release_candidate_payload,
        )
    except (
        TimeoutError,
        GitHubReadUnavailable,
        httpx.RequestError,
    ) as error:
        raise VersionDomainError(
            "release_publish_failed",
            "GitHub API 暂时不可达，请稍后重试",
        ) from error
    if response.status_code == 404:
        return []
    if response.status_code >= 400:
        raise VersionDomainError(
            "release_publish_failed",
            f"GitHub release 列表接口返回 {response.status_code}",
        )

    release_items = response.json()
    plugin = await _ensure_plugin(db, plugin_id)
    current_owner, current_repo = _parse_github_repo(plugin.repo_url)
    if (
        (current_owner.lower(), current_repo.lower())
        != (owner.lower(), repo.lower())
    ):
        raise VersionDomainError(
            "release_repo_mismatch",
            "插件仓库绑定已变化，请重新获取 Release",
        )
    if plugin.author_id != actor_id and not actor_can_manage_all:
        raise VersionDomainError("forbidden", "没有权限管理此插件的版本")
    release_urls = [str(item.get("html_url") or "") for item in release_items]
    publication_states = await VersionService.get_release_publication_states(
        db,
        plugin,
        release_urls,
    )
    candidates: list[VersionReleaseCandidate] = []
    for item in release_items:
        assets = item.get("assets") or []
        asset_names = [str(asset.get("name") or "") for asset in assets]
        release_url = str(item.get("html_url") or "")
        publication = publication_states[release_url]
        candidates.append(
            VersionReleaseCandidate(
                tag_name=str(item.get("tag_name") or ""),
                name=item.get("name"),
                release_url=release_url,
                published_at=item.get("published_at"),
                draft=bool(item.get("draft")),
                prerelease=bool(item.get("prerelease")),
                asset_names=asset_names,
                has_package_asset=any(
                    name.lower().endswith((".neko-plugin", ".neko-bundle"))
                    for name in asset_names
                ),
                publication_state=publication.publication_state,
                existing_version_id=publication.existing_version_id,
                yanked_reason=publication.yanked_reason,
            )
        )
    return [candidate for candidate in candidates if candidate.release_url and candidate.tag_name]



@router.get(
    "/plugins/{plugin_id}/versions/latest",
    response_model=VersionSchema,
)
async def get_latest_plugin_version(
    plugin_id: int,
    channel: Literal["stable", "beta"] = Query(
        default="stable", description="目标渠道，默认 stable"
    ),
    db: AsyncSession = Depends(get_db),
):
    """仅返回 is_latest=true AND yanked_at IS NULL 的那条；找不到 404。

    R0 灵魂条款：返回的 package_url 必然指向真实可下载、字节级 sha256 与
    package_sha256 严格一致的 .neko-plugin / .neko-bundle，永远不会
    fallback 到 repo_url 等其他字段。
    """
    plugin = await _ensure_public_plugin(db, plugin_id)
    version = await VersionService.get_latest(db, plugin.id, channel=channel)
    if version is None:
        raise VersionDomainError(
            "latest_version_not_found",
            "该插件在此 channel 暂无可用版本",
        )
    return version


@router.post(
    "/plugins/{plugin_id}/versions/publish-from-release",
    response_model=VersionSchema,
    status_code=status.HTTP_201_CREATED,
)
async def publish_version_from_release(
    plugin_id: int,
    body: VersionPublishRequest,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    """作者 / 管理员通过 GitHub release URL 发版。

    详细行为见 `VersionService.publish_from_release` 与 spec R3。"""
    plugin = await _ensure_plugin(db, plugin_id)
    version = await VersionService.publish_from_release(
        db,
        plugin=plugin,
        actor=current_user,
        release_url=body.release_url,
        channel=body.channel,
        changelog=body.changelog,
    )
    return version


@router.post(
    "/plugins/{plugin_id}/versions/{version_id}/yank",
    response_model=VersionYankResponse,
)
async def yank_plugin_version(
    plugin_id: int,
    version_id: int,
    body: VersionYankRequest,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    """撤回单向。如被撤回的是 latest，自动晋级该 channel 的次新非 yanked 版本。"""
    plugin = await _ensure_plugin(db, plugin_id)
    version = await VersionService.get_version_by_id(db, version_id)
    if version is None or version.plugin_id != plugin_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.versions.versionDoesNotExist'),
        )
    yanked, promoted = await VersionService.yank(
        db,
        plugin=plugin,
        version=version,
        actor=current_user,
        reason=body.reason,
    )
    return VersionYankResponse(yanked=yanked, promoted=promoted)
