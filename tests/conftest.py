import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest_asyncio
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

os.environ.setdefault("ENVIRONMENT", "development")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import Base, get_db
from app.core.security import (
    get_current_desktop_user,
    get_current_user,
    get_current_user_optional,
    get_password_hash,
    security,
)
from app.core.time import utc_now
from app.main import app
from app.models import User
from app.routers import submissions as submissions_router
from app.services.readiness_service import expected_migration_heads
from app.services.personalization_projection_client import close_projection_client
from app.services.repository_target_resolver import VerifiedRepositoryTarget
from app.utils.plugin_validator import parse_github_repository


class TestRepositoryTargetResolver:
    async def resolve(
        self,
        repo_url: str,
        *,
        submitted_ref: str | None,
        claimed_commit: str | None,
    ) -> VerifiedRepositoryTarget:
        canonical = parse_github_repository(repo_url)
        owner, repository = canonical.owner, canonical.repository
        commit_sha = (claimed_commit or "0" * 40).lower()
        return VerifiedRepositoryTarget(
            owner=owner,
            repository=repository,
            submitted_ref=submitted_ref or "main",
            commit_sha=commit_sha,
            commit_url=f"https://github.com/{owner}/{repository}/commit/{commit_sha}",
        )


MARKET_TEST_PERMISSIONS = {
    "authorization:manage",
    "system:settings", "system:logs", "system:role",
    "system:permission_definition", "system:user", "plugin:review",
    "plugin:manage", "plugin:category", "plugin:zone", "plugin:signature",
    "plugin:submit_logs",
}
@pytest_asyncio.fixture()
async def db_session() -> AsyncIterator[AsyncSession]:
    configured_database_url = os.environ.get("MARKET_TEST_DATABASE_URL")
    if configured_database_url:
        parsed_url = make_url(configured_database_url)
        if parsed_url.get_backend_name() != "postgresql":
            raise RuntimeError(
                "MARKET_TEST_DATABASE_URL only supports isolated PostgreSQL test databases"
            )
        if not (parsed_url.database or "").endswith("_test"):
            raise RuntimeError(
                "refusing to reset PostgreSQL database without a _test suffix"
            )
        engine = create_async_engine(configured_database_url)
    else:
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    SessionLocal = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    async with engine.begin() as conn:
        if configured_database_url:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        await conn.execute(
            text("INSERT INTO alembic_version (version_num) VALUES (:version_num)"),
            [
                {"version_num": revision}
                for revision in sorted(expected_migration_heads())
            ],
        )

    async with SessionLocal() as session:
        yield session

    async with engine.begin() as conn:
        if configured_database_url:
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        else:
            await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture()
async def client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    await close_projection_client()
    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def override_current_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ) -> User:
        if credentials is None or not credentials.credentials.startswith("test-ory-token:"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="test token required",
            )
        username = credentials.credentials.removeprefix("test-ory-token:")
        result = await db_session.execute(
            select(User)
            .where(User.username == username)
            .where(User.deleted_at.is_(None))
            .execution_options(populate_existing=True)
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="test user not found",
            )
        permissions_by_user = db_session.info.setdefault("test_auth_permissions", {})
        permission_codes = set(permissions_by_user.get(user.username, set()))
        user.set_authorization_access(permissions=permission_codes)
        return user

    async def override_current_user_optional(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ) -> User | None:
        if credentials is None:
            return None
        return await override_current_user(credentials)

    original_target_resolver = submissions_router.service.repository_target_resolver
    submissions_router.service.repository_target_resolver = TestRepositoryTargetResolver()
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_current_user
    app.dependency_overrides[get_current_desktop_user] = override_current_user
    app.dependency_overrides[get_current_user_optional] = override_current_user_optional
    try:
        async with AsyncClient(app=app, base_url="http://test") as test_client:
            yield test_client
    finally:
        await close_projection_client()
        submissions_router.service.repository_target_resolver = original_target_resolver
        app.dependency_overrides.clear()


async def create_test_user(
    db: AsyncSession,
    username: str = "admin",
    email: str = "admin@example.com",
    password: str = "Str0ngPass!42",
    is_admin: bool = False,
    email_verified: bool = True,
) -> User:
    user = User(
        username=username,
        email=email,
        ory_subject=f"test:{username}",
        hashed_password=get_password_hash(password),
        is_active=True,
        email_verified_at=utc_now() if email_verified else None,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    if is_admin:
        permissions_by_user = db.info.setdefault("test_auth_permissions", {})
        permissions_by_user[user.username] = set(MARKET_TEST_PERMISSIONS)
    return user


async def grant_permission(
    db: AsyncSession,
    user: User,
    permission_code: str,
    *,
    level: int = 100,
) -> None:
    del level
    permissions_by_user = db.info.setdefault("test_auth_permissions", {})
    permissions = set(permissions_by_user.get(user.username, set()))
    permissions.add(permission_code)
    permissions_by_user[user.username] = permissions



# ─── 版本管理特性共享 fixture（被 tests/integration/ 与 tests/properties/ 共用） ─

import hashlib
import io
import json
import tomllib
import zipfile
from typing import Any

import httpx
import pytest
import respx

from app.models import Plugin
from app.models.plugin import PluginStatus


def build_zip_with_metadata(
    payload: bytes = b"hello",
    *,
    payload_hash: str | None = None,
    asset_filename: str = "plugin.bin",
) -> bytes:
    """构造一个最小合法的 .neko-plugin ZIP 字节流。

    payload_hash 决定 metadata.toml 中 [payload].hash 的值；为 None 时省略
    该字段（用于测试 payload_hash 缺失的鲁棒路径，对应 spec R3.9）。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if payload_hash is not None:
            metadata = (
                "[payload]\n"
                f'hash = "{payload_hash}"\n'
                'hash_algorithm = "sha256"\n'
            )
        else:
            metadata = "# no payload section\n"
        zf.writestr("metadata.toml", metadata)
        zf.writestr(f"payload/{asset_filename}", payload)
    return buf.getvalue()



@pytest.fixture
def mock_github_release():
    """工厂 fixture：注册 mock release 元数据 + asset 下载。

    用法：
        url, sha = mock_github_release(
            asset_bytes=zip_bytes,
            tag="v1.0.0",
            owner="alice",
            repo="myplugin",
        )
    返回 (release_html_url, sha256_hex_lower)。
    """
    with respx.mock(assert_all_called=False) as router:
        sequence = {"value": 0}

        def _factory(
            *,
            asset_bytes: bytes,
            tag: str,
            owner: str,
            repo: str,
            target_commitish: str = "0123456789abcdef0123456789abcdef01234567",
            asset_name: str | None = None,
            workflow_event: str = "push",
            workflow_head_branch: str | None = None,
            evidence_ref_type: str = "tag",
            evidence_ref_name: str | None = None,
            evidence_package_sha256: str | None = None,
            action_artifact_package_sha256: str | None = None,
            action_artifact_total_count: int = 1,
            include_evidence: bool = True,
        ) -> tuple[str, str]:
            sequence["value"] += 1
            workflow_run_id = 12345 + sequence["value"]
            artifact_id = 9001 + sequence["value"]
            evidence_asset_id = 8001 + sequence["value"]
            asset_name = asset_name or f"{repo}.neko-plugin"
            html_url = f"https://github.com/{owner}/{repo}/releases/tag/{tag}"
            asset_url = (
                f"https://github.com/{owner}/{repo}/releases/download/{tag}/{asset_name}"
            )
            evidence_url = (
                f"https://github.com/{owner}/{repo}/releases/download/{tag}/market-evidence.json"
            )
            package_sha = hashlib.sha256(asset_bytes).hexdigest()
            verifier_commit = "f" * 40
            payload_hash = None
            try:
                with zipfile.ZipFile(io.BytesIO(asset_bytes)) as archive:
                    metadata = tomllib.loads(
                        archive.read("metadata.toml").decode("utf-8")
                    )
                    candidate = metadata.get("payload", {}).get("hash")
                    if isinstance(candidate, str):
                        payload_hash = candidate
            except (KeyError, UnicodeDecodeError, zipfile.BadZipFile, tomllib.TOMLDecodeError):
                pass
            evidence = json.dumps(
                {
                    "schema_version": 1,
                    "mode": "release",
                    "ref_type": evidence_ref_type,
                    "ref_name": evidence_ref_name or tag,
                    "plugin_id": asset_name.removesuffix(".neko-plugin").removesuffix(".neko-bundle"),
                    "version": tag.removeprefix("v").removeprefix("V"),
                    "source_commit": target_commitish,
                    "workflow_run_id": workflow_run_id,
                    "neko_repository": "Project-N-E-K-O/N.E.K.O",
                    "neko_commit": verifier_commit,
                    "package": {
                        "name": asset_name,
                        "sha256": evidence_package_sha256 or package_sha,
                        "size": len(asset_bytes),
                        "payload_hash": payload_hash,
                    },
                },
                sort_keys=True,
            ).encode()
            action_evidence_payload = json.loads(evidence)
            if action_artifact_package_sha256 is not None:
                action_evidence_payload["package"]["sha256"] = (
                    action_artifact_package_sha256
                )
            action_evidence = json.dumps(
                action_evidence_payload,
                sort_keys=True,
            ).encode()
            action_artifact_buffer = io.BytesIO()
            with zipfile.ZipFile(
                action_artifact_buffer,
                "w",
                compression=zipfile.ZIP_DEFLATED,
            ) as archive:
                archive.writestr("market-evidence.json", action_evidence)
            action_artifact = action_artifact_buffer.getvalue()
            assets = [
                {
                    "name": asset_name,
                    "browser_download_url": asset_url,
                    "size": len(asset_bytes),
                    "digest": f"sha256:{package_sha}",
                }
            ]
            if include_evidence:
                assets.append(
                    {
                        "id": evidence_asset_id,
                        "name": "market-evidence.json",
                        "browser_download_url": evidence_url,
                        "size": len(evidence),
                    }
                )
            release_payload: dict[str, Any] = {
                "tag_name": tag,
                "html_url": html_url,
                "target_commitish": target_commitish,
                "assets": assets,
            }
            api_url = (
                f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
            )
            router.get(api_url).mock(
                return_value=httpx.Response(200, json=release_payload)
            )
            router.get(asset_url).mock(
                return_value=httpx.Response(
                    200,
                    content=asset_bytes,
                    headers={"Content-Type": "application/octet-stream"},
                )
            )
            if include_evidence:
                evidence_download_url = (
                    f"https://api.github.com/repos/{owner}/{repo}/releases/"
                    f"assets/{evidence_asset_id}"
                )
                router.get(evidence_download_url).mock(
                    return_value=httpx.Response(
                        200,
                        content=evidence,
                        headers={"Content-Type": "application/json"},
                    )
                )
                router.get(
                    f"https://api.github.com/repos/{owner}/{repo}/actions/runs/{workflow_run_id}"
                ).mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "status": "completed",
                            "conclusion": "success",
                            "event": workflow_event,
                            "head_branch": workflow_head_branch or tag,
                            "path": ".github/workflows/release.yml",
                            "head_sha": target_commitish,
                            "referenced_workflows": [
                                {
                                    "path": (
                                        "Project-N-E-K-O/N.E.K.O/.github/workflows/"
                                        "plugin-market-release.yml@main"
                                    ),
                                    "sha": verifier_commit,
                                }
                            ],
                        },
                    )
                )
                artifact_url = (
                    f"https://api.github.com/repos/{owner}/{repo}"
                    f"/actions/artifacts/{artifact_id}/zip"
                )
                router.get(
                    f"https://api.github.com/repos/{owner}/{repo}"
                    f"/actions/runs/{workflow_run_id}/artifacts",
                    params={"per_page": "100"},
                ).mock(
                    return_value=httpx.Response(
                        200,
                        json={
                            "total_count": action_artifact_total_count,
                            "artifacts": [
                                {
                                    "id": artifact_id,
                                    "name": (
                                        f"{asset_name.removesuffix('.neko-plugin').removesuffix('.neko-bundle')}"
                                        "-market-evidence"
                                    ),
                                    "expired": False,
                                    "size_in_bytes": len(action_artifact),
                                    "archive_download_url": artifact_url,
                                }
                            ],
                        },
                    )
                )
                router.get(artifact_url).mock(
                    return_value=httpx.Response(
                        200,
                        content=action_artifact,
                        headers={"Content-Type": "application/zip"},
                    )
                )
            return html_url, package_sha

        yield _factory



@pytest_asyncio.fixture
async def make_plugin(db_session: AsyncSession):
    """工厂 fixture：在 db_session 内插一条 APPROVED plugin。"""

    counter = {"i": 0}

    async def _factory(
        *,
        author: User,
        repo_url: str = "https://github.com/alice/myplugin",
        slug: str | None = None,
        name: str | None = None,
    ) -> Plugin:
        counter["i"] += 1
        idx = counter["i"]
        plugin = Plugin(
            name=name or f"plugin-{idx}",
            slug=slug or repo_url.rstrip("/").split("/")[-1],
            author_id=author.id,
            author_name=author.username,
            repo_url=repo_url,
            zone_id=None,
            tags=[],
            status=PluginStatus.APPROVED,
        )
        db_session.add(plugin)
        await db_session.commit()
        await db_session.refresh(plugin)
        return plugin

    return _factory


async def login(client, username: str, password: str = "Str0ngPass!42") -> str:
    """Return a test-only bearer token; product auth is Ory-only."""
    return f"test-ory-token:{username}"
