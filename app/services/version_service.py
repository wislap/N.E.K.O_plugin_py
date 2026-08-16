"""版本服务（重构后）。

对外版本操作包括：
- `publish_from_release` 作者发版（拉 GitHub release → 冻结 hash → 落库）
- `publish_verified_release` 匿名标准 Release 自动发版
- `yank` 撤回单向（自动晋级次新版本 + 写通知 + audit log）
- `list_versions` 按 channel / yank 过滤的列表
- `get_latest` (plugin, channel) 上 is_latest=true AND yanked_at IS NULL 的那条

旧的 `create_version` / `delete_version` / `_sync_plugin_current_version` 已删除
（spec market-version-management，参见 R8 路由删除条款）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
from typing import List, Literal, Optional

from sqlalchemy import desc, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.errors.version_errors import ReleaseFetchError, VersionDomainError
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.models.version import Version
from app.services.notification_service import NotificationService
from app.services.release_fetcher import (
    ReleaseFetcher,
    parse_release_reference,
)
from app.services.transactions import (
    commit_or_rollback,
    end_read_transaction_before_io,
)

logger = logging.getLogger(__name__)

ALLOWED_CHANNELS = ("stable", "beta")
ChannelLiteral = Literal["stable", "beta"]
PublicationStateLiteral = Literal["available", "published", "yanked"]
_HEX_CHARS = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class ReleasePublicationState:
    publication_state: PublicationStateLiteral
    existing_version_id: int | None = None
    yanked_reason: str | None = None


def _is_valid_package_sha256(value: str | None) -> bool:
    raw = (value or "").strip().lower()
    return (
        len(raw) == 64
        and raw != "0" * 64
        and all(ch in _HEX_CHARS for ch in raw)
    )


def _can_manage_all_versions(user: User) -> bool:
    """Return whether Auth grants global plugin management."""
    return user.has_permission("plugin:manage")


def _ensure_can_manage_versions(plugin: Plugin, actor: User) -> None:
    if actor.id == plugin.author_id or _can_manage_all_versions(actor):
        return
    raise VersionDomainError("forbidden", "没有权限管理此插件的版本")


def _ensure_channel_valid(channel: str) -> None:
    if channel not in ALLOWED_CHANNELS:
        raise VersionDomainError(
            "invalid_channel",
            f"不支持的 channel: {channel}（仅允许 {', '.join(ALLOWED_CHANNELS)}）",
        )


def _existing_version_conflict(
    *,
    version_name: str,
    yanked_at: datetime | None,
    active_message: str,
) -> VersionDomainError:
    if yanked_at is not None:
        return VersionDomainError(
            "version_yanked_cannot_republish",
            f"v{version_name} 已撤回且不可重新发布；请修复后创建新版本号",
        )
    return VersionDomainError("version_already_exists", active_message)


def _normalized_tag_release_url(
    *,
    release_url: str | None,
    plugin_repo_url: str,
) -> str | None:
    if not release_url:
        return None
    try:
        return parse_release_reference(
            release_url=release_url,
            plugin_repo_url=plugin_repo_url,
        ).normalized_tag_url
    except ReleaseFetchError:
        return None


async def _serialize_plugin_write(db: AsyncSession, plugin_id: int) -> None:
    """Serialize one plugin's version transition at the write boundary."""
    bind = db.get_bind()
    if bind.dialect.name == "sqlite":
        if db.in_transaction():
            # The service only performs reads before this boundary. Commit that
            # read transaction so BEGIN IMMEDIATE can acquire the SQLite writer
            # lock without expiring caller-owned ORM objects via rollback.
            await db.commit()
        await db.execute(text("BEGIN IMMEDIATE"))
        return

    await db.execute(
        select(Plugin.id).where(Plugin.id == plugin_id).with_for_update()
    )


class VersionService:
    """重构后的版本服务，所有写入路径都经过 commit_or_rollback 事务包装。"""

    @staticmethod
    async def get_version_by_id(db: AsyncSession, version_id: int) -> Optional[Version]:
        return await db.get(Version, version_id)

    @staticmethod
    async def get_release_publication_states(
        db: AsyncSession,
        plugin: Plugin,
        release_urls: list[str],
    ) -> dict[str, ReleasePublicationState]:
        """Classify tag releases without changing immutable version facts."""
        existing_rows = (
            await db.execute(
                select(
                    Version.id,
                    Version.release_url,
                    Version.yanked_at,
                    Version.yanked_reason,
                ).where(
                    Version.plugin_id == plugin.id,
                    Version.release_url.is_not(None),
                )
            )
        ).all()
        existing_by_release: dict[str, ReleasePublicationState] = {}
        for version_id, release_url, yanked_at, yanked_reason in existing_rows:
            normalized_url = _normalized_tag_release_url(
                release_url=release_url,
                plugin_repo_url=plugin.repo_url,
            )
            if normalized_url is None:
                continue
            existing_by_release[normalized_url] = ReleasePublicationState(
                publication_state="yanked" if yanked_at is not None else "published",
                existing_version_id=version_id,
                yanked_reason=yanked_reason if yanked_at is not None else None,
            )

        states: dict[str, ReleasePublicationState] = {}
        for release_url in release_urls:
            normalized_url = _normalized_tag_release_url(
                release_url=release_url,
                plugin_repo_url=plugin.repo_url,
            )
            states[release_url] = existing_by_release.get(
                normalized_url or "",
                ReleasePublicationState(publication_state="available"),
            )
        return states


    @staticmethod
    async def list_versions(
        db: AsyncSession,
        plugin_id: int,
        *,
        channel: Optional[ChannelLiteral] = None,
        include_yanked: bool = False,
    ) -> List[Version]:
        """按 created_at desc 返回版本列表。

        - `channel=None` 返回所有 channel 的版本；
        - `include_yanked=False`（默认）过滤 `yanked_at IS NOT NULL` 的行。
        """
        query = select(Version).where(Version.plugin_id == plugin_id)
        if channel is not None:
            query = query.where(Version.channel == channel)
        if not include_yanked:
            query = query.where(Version.yanked_at.is_(None))
        query = query.order_by(desc(Version.created_at), desc(Version.id))
        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def get_latest(
        db: AsyncSession,
        plugin_id: int,
        *,
        channel: ChannelLiteral = "stable",
    ) -> Optional[Version]:
        """仅返回 `is_latest=True AND yanked_at IS NULL` 的版本，至多一条。

        R0 灵魂条款：要返回的 latest 必须是真实可下载（package_url 非空且
        package_sha256 是 64 字符 hex）。legacy 数据 / 手填残缺数据被过滤
        掉，调用方据此返回 404 latest_version_not_found。
        """
        query = (
            select(Version)
            .where(
                Version.plugin_id == plugin_id,
                Version.channel == channel,
                Version.is_latest.is_(True),
                Version.yanked_at.is_(None),
                Version.package_url.is_not(None),
                Version.package_url != "",
                Version.package_sha256.is_not(None),
                Version.package_sha256 != "",
            )
        )
        result = await db.execute(query)
        for version in result.scalars().all():
            if _is_valid_package_sha256(version.package_sha256):
                return version
        return None


    @staticmethod
    async def publish_from_release(
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor: User,
        release_url: str,
        channel: str = "stable",
        changelog: Optional[str] = None,
        fetcher: Optional[ReleaseFetcher] = None,
    ) -> Version:
        """R3 主流程。

        步骤（与 design 节"VersionService 重构"严格对齐）：

        1. 校验 channel、权限与 release 仓库归属。
        2. 对已提交的同 tag release URL 本地快速返回冲突。
        3. 调 ReleaseFetcher 核验 release digest / 小型 Action evidence。
        4. 事务内：把同 plugin + 同 channel 的旧 latest 置 false；插入新行。
        5. IntegrityError 转 `version_already_exists`（来自 (plugin_id, version)
           唯一索引或 (plugin_id, channel) WHERE is_latest=1 部分唯一索引）。
        """
        _ensure_channel_valid(channel)
        _ensure_can_manage_versions(plugin, actor)
        version, _ = await VersionService._publish_release(
            db,
            plugin=plugin,
            actor_id=actor.id,
            release_url=release_url,
            channel=channel,
            changelog=changelog,
            fetcher=fetcher,
            require_verified=False,
            idempotent=False,
            actor_can_manage_all=_can_manage_all_versions(actor),
        )
        return version

    @staticmethod
    async def publish_verified_release(
        db: AsyncSession,
        *,
        plugin: Plugin,
        release_url: str,
        fetcher: Optional[ReleaseFetcher] = None,
    ) -> tuple[Version, bool]:
        """Publish a standard verified release without a Market actor."""
        return await VersionService._publish_release(
            db,
            plugin=plugin,
            actor_id=None,
            release_url=release_url,
            channel="stable",
            changelog=None,
            fetcher=fetcher,
            require_verified=True,
            idempotent=True,
            actor_can_manage_all=False,
        )

    @staticmethod
    async def _publish_release(
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor_id: int | None,
        release_url: str,
        channel: str,
        changelog: Optional[str],
        fetcher: Optional[ReleaseFetcher],
        require_verified: bool,
        idempotent: bool,
        actor_can_manage_all: bool,
    ) -> tuple[Version, bool]:

        plugin_id = plugin.id
        plugin_repo_url = plugin.repo_url
        plugin_slug = plugin.slug
        if not plugin_repo_url:
            # 只有 repo_url 已配置才允许发版（spec R3.3 校验前置条件）
            raise VersionDomainError(
                "release_repo_mismatch",
                "插件未配置 GitHub 仓库地址，无法校验 release 归属",
            )

        requested_reference = parse_release_reference(
            release_url=release_url,
            plugin_repo_url=plugin_repo_url,
        )
        requested_release_url = requested_reference.normalized_tag_url
        if requested_release_url is not None:
            existing_query = select(
                Version.version,
                Version.release_url,
                Version.yanked_at,
            ).where(
                Version.plugin_id == plugin_id,
                Version.release_url.is_not(None),
            )
            existing_versions = (await db.execute(existing_query)).all()
            for (
                existing_version_name,
                existing_release_url,
                existing_yanked_at,
            ) in existing_versions:
                existing_normalized_url = _normalized_tag_release_url(
                    release_url=existing_release_url,
                    plugin_repo_url=plugin_repo_url,
                )
                if existing_normalized_url == requested_release_url:
                    if (
                        idempotent
                        and existing_yanked_at is None
                    ):
                        existing_version = await db.scalar(
                            select(Version).where(
                                Version.plugin_id == plugin_id,
                                Version.release_url == existing_release_url,
                            )
                        )
                        if (
                            existing_version is not None
                            and existing_version.verification_status == "passed"
                        ):
                            return existing_version, True
                    raise _existing_version_conflict(
                        version_name=existing_version_name,
                        yanked_at=existing_yanked_at,
                        active_message="该 GitHub Release 已发布",
                    )

        await end_read_transaction_before_io(db)

        fetcher = fetcher or ReleaseFetcher()
        # ReleaseFetchError 由全局 handler 透传转 4xx/502；不在此 catch
        resolved = await fetcher.fetch_and_resolve(
            release_url=release_url,
            plugin_repo_url=plugin_repo_url,
            expected_plugin_id=plugin_slug,
        )
        if require_verified and resolved.verification_status != "passed":
            raise VersionDomainError(
                "release_verification_rejected",
                "GitHub release 未提供可验证的标准发布证据",
            )

        new_version: Optional[Version] = None
        already_published = False
        try:
            async with commit_or_rollback(db):
                await _serialize_plugin_write(db, plugin_id)
                current_plugin = await db.scalar(
                    select(Plugin)
                    .where(Plugin.id == plugin_id)
                    .execution_options(populate_existing=True)
                )
                if (
                    current_plugin is None
                    or current_plugin.slug != plugin_slug
                    or current_plugin.status != PluginStatus.APPROVED
                ):
                    raise VersionDomainError(
                        "release_repo_mismatch",
                        "插件审核状态或仓库绑定已变化，请重新发布",
                    )
                if (
                    actor_id is not None
                    and actor_id != current_plugin.author_id
                    and not actor_can_manage_all
                ):
                    raise VersionDomainError(
                        "forbidden",
                        "没有权限管理此插件的版本",
                    )
                try:
                    parse_release_reference(
                        release_url=release_url,
                        plugin_repo_url=current_plugin.repo_url,
                    )
                except ReleaseFetchError as error:
                    raise VersionDomainError(
                        "release_repo_mismatch",
                        "插件审核状态或仓库绑定已变化，请重新发布",
                    ) from error
                existing_version = await db.scalar(
                    select(Version).where(
                        Version.plugin_id == plugin_id,
                        Version.version == resolved.release_tag,
                    )
                )
                if existing_version is not None:
                    if (
                        idempotent
                        and existing_version.yanked_at is None
                        and existing_version.verification_status == "passed"
                        and _normalized_tag_release_url(
                            release_url=existing_version.release_url,
                            plugin_repo_url=plugin_repo_url,
                        )
                        == _normalized_tag_release_url(
                            release_url=resolved.release_url_canonical,
                            plugin_repo_url=plugin_repo_url,
                        )
                    ):
                        new_version = existing_version
                        already_published = True
                    else:
                        raise _existing_version_conflict(
                            version_name=existing_version.version,
                            yanked_at=existing_version.yanked_at,
                            active_message=f"该版本号 {resolved.release_tag} 已存在",
                        )
                else:
                    # 1) 把同 plugin + 同 channel 的旧 latest 置 false
                    old_latest_q = select(Version).where(
                        Version.plugin_id == plugin_id,
                        Version.channel == channel,
                        Version.is_latest.is_(True),
                    )
                    for stale in (await db.execute(old_latest_q)).scalars().all():
                        stale.is_latest = False
                    # 让 partial unique index 在 flush 时看到 is_latest=false
                    await db.flush()

                    # 2) 插入新 Version 行
                    new_version = Version(
                        plugin_id=plugin_id,
                        version=resolved.release_tag,
                        channel=channel,
                        is_latest=True,
                        yanked_at=None,
                        changelog=changelog,
                        download_url=resolved.package_url,
                        package_url=resolved.package_url,
                        package_sha256=resolved.package_sha256.lower(),
                        payload_hash=resolved.payload_hash,
                        release_tag=resolved.release_tag,
                        release_url=resolved.release_url_canonical,
                        source_commit=resolved.source_commit or None,
                        source_repo_url=plugin_repo_url,
                        published_by=actor_id,
                        verification_status=resolved.verification_status,
                        verification_summary=resolved.verification_summary,
                    )
                    db.add(new_version)
                    await db.flush()
        except IntegrityError as exc:
            # commit_or_rollback has already rolled back, so verify the domain
            # fact before translating a database error into a public conflict.
            duplicate_version = await db.scalar(
                select(Version).where(
                    Version.plugin_id == plugin_id,
                    Version.version == resolved.release_tag,
                )
            )
            if duplicate_version is not None:
                logger.info(
                    "version.publish_release outcome=failed plugin_id=%s "
                    "actor_id=%s release_url=%s channel=%s "
                    "error_kind=duplicate_version",
                    plugin_id, actor_id, release_url, channel,
                )
                raise _existing_version_conflict(
                    version_name=duplicate_version.version,
                    yanked_at=duplicate_version.yanked_at,
                    active_message=f"该版本号 {resolved.release_tag} 已存在",
                ) from exc

            logger.exception(
                "version.publish_release outcome=failed plugin_id=%s "
                "actor_id=%s release_url=%s channel=%s "
                "error_kind=unexpected_integrity",
                plugin_id, actor_id, release_url, channel,
            )
            raise

        assert new_version is not None  # commit_or_rollback 没抛即代表 commit 成功
        await db.refresh(new_version)
        logger.info(
            "version.publish_release outcome=success plugin_id=%s "
            "actor_id=%s release_url=%s channel=%s version=%s",
            plugin_id, actor_id, release_url, channel,
            resolved.release_tag,
        )
        return new_version, already_published


    @staticmethod
    async def yank(
        db: AsyncSession,
        *,
        plugin: Plugin,
        version: Version,
        actor: User,
        reason: str,
    ) -> tuple[Version, Optional[Version]]:
        """R4 主流程。

        - 校验权限 / 非已 yanked。
        - 事务内：标记 yanked_*；如是 latest 则查找次新非 yanked 版本切 latest。
        - 提交后给作者发 notification（仅当 latest 发生变化时）。
        - 返回 (yanked_version, promoted_version | None)。

        注意：如果 actor 就是作者，仍会发通知 —— 通知文案区分操作者身份
        以便作者在多个客户端 / 多个浏览器之间保持记录可追溯。
        """
        _ensure_can_manage_versions(plugin, actor)

        if version.plugin_id != plugin.id:
            # 路由层已校验，此处 defensive
            raise VersionDomainError("forbidden", "版本不属于该插件")

        if version.yanked_at is not None:
            raise VersionDomainError("version_already_yanked", "该版本已被撤回")

        plugin_id = plugin.id
        plugin_name = plugin.name
        plugin_author_id = plugin.author_id
        version_id = version.id
        actor_id = actor.id
        actor_can_manage_all = _can_manage_all_versions(actor)
        promoted: Optional[Version] = None
        yanked_version: Optional[Version] = None
        latest_changed = False

        async with commit_or_rollback(db):
            await _serialize_plugin_write(db, plugin_id)
            yanked_version = await db.get(
                Version,
                version_id,
                populate_existing=True,
            )
            if yanked_version is None or yanked_version.plugin_id != plugin_id:
                raise VersionDomainError("forbidden", "版本不属于该插件")
            if yanked_version.yanked_at is not None:
                raise VersionDomainError(
                    "version_already_yanked",
                    "该版本已被撤回",
                )

            now = utc_now()
            yanked_version.yanked_at = now
            yanked_version.yanked_reason = reason
            yanked_version.yanked_by = actor_id

            if yanked_version.is_latest:
                latest_changed = True
                yanked_version.is_latest = False
                # 让 partial unique index 在 flush 时看到旧 latest 已让位
                await db.flush()

                candidate_q = (
                    select(Version)
                    .where(
                        Version.plugin_id == plugin_id,
                        Version.channel == yanked_version.channel,
                        Version.yanked_at.is_(None),
                        Version.id != version_id,
                    )
                    .order_by(desc(Version.created_at), desc(Version.id))
                    .limit(1)
                )
                promoted = (await db.execute(candidate_q)).scalar_one_or_none()
                if promoted is not None:
                    promoted.is_latest = True
                    await db.flush()

            # 仅在 latest 发生变化时通知作者（避免对非 latest 的撤回也吵作者）
            if latest_changed:
                actor_key = (
                    "notifications.version_yanked_by_admin.title"
                    if actor_can_manage_all and actor_id != plugin_author_id
                    else "notifications.version_yanked_by_author.title"
                )
                NotificationService.add(
                    db,
                    user_id=plugin_author_id,
                    type="version.yanked",
                    title_key=actor_key,
                    title_params={
                        "plugin": plugin_name,
                        "version": yanked_version.version,
                        "channel": yanked_version.channel,
                    },
                    content=reason,
                    target_url=f"/plugin/{plugin_id}?tab=versions",
                )

        assert yanked_version is not None
        await db.refresh(yanked_version)
        if promoted is not None:
            await db.refresh(promoted)
        logger.info(
            "version.yank outcome=success plugin_id=%s version_id=%s "
            "actor_id=%s latest_changed=%s promoted_version_id=%s",
            plugin_id, version_id, actor_id, latest_changed,
            promoted.id if promoted else None,
        )
        return yanked_version, promoted
