from __future__ import annotations
from app.i18n import tr

import base64
import binascii
import tomllib
from typing import Any

import httpx

from app.core.config import settings
from app.schemas.plugin_submission import RepositoryPreview
from app.services.repository_target_resolver import (
    GitHubRepositoryTargetResolver,
    repository_target_resolver,
)

MAX_PLUGIN_TOML_BYTES = 64 * 1024


class GitHubRepositoryPreviewService:
    """Read bounded, declarative repository metadata through GitHub's API."""

    def __init__(
        self,
        *,
        target_resolver: GitHubRepositoryTargetResolver = repository_target_resolver,
        token: str | None = None,
        api_base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.target_resolver = target_resolver
        self.token = token if token is not None else settings.GITHUB_TOKEN
        self.api_base_url = api_base_url or settings.GITHUB_API_BASE_URL
        self.transport = transport

    async def preview(
        self,
        *,
        repo_url: str,
        submitted_ref: str | None,
    ) -> RepositoryPreview:
        owner, repository = self.target_resolver.parse_repository(repo_url)
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "N.E.K.O-Plugin-Market",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        warnings: list[str] = []
        repository_payload: dict[str, Any]
        plugin_payload: dict[str, Any] = {}
        workflow_status: str = "unknown"
        async with httpx.AsyncClient(
            base_url=self.api_base_url,
            headers=headers,
            timeout=httpx.Timeout(settings.GITHUB_API_TIMEOUT_SECONDS),
            transport=self.transport,
        ) as client:
            try:
                repository_response = await client.get(f"/repos/{owner}/{repository}")
                repository_response.raise_for_status()
                candidate = repository_response.json()
                if not isinstance(candidate, dict):
                    raise ValueError(tr('api.auto.repository_preview_service.githubReturnedInvalidRepositoryInformation'))
                if candidate.get("private") is not False:
                    raise ValueError(tr('api.auto.repository_preview_service.repositoryPreviewOnlySupportsPublicGithubRepositories'))
                repository_payload = candidate
            except ValueError:
                raise
            except httpx.HTTPStatusError as error:
                if error.response.status_code == 404:
                    raise ValueError(tr('api.auto.repository_preview_service.theGithubRepositoryDoesNotExistOrIs')) from error
                if error.response.status_code == 429:
                    raise ValueError(tr('api.auto.repository_target_resolver.githubApiRequestQuotaHasBeenExhaustedPlease')) from error
                raise ValueError(tr('api.auto.repository_preview_service.githubWarehouseInformationCannotBeReadTemporarily2')) from error
            except httpx.HTTPError as error:
                raise ValueError(tr('api.auto.repository_preview_service.githubWarehouseInformationCannotBeReadTemporarily2')) from error

            effective_ref = submitted_ref or self._bounded_string(
                repository_payload.get("default_branch"),
                120,
            )
            target = await self.target_resolver.resolve(
                repo_url,
                submitted_ref=effective_ref,
                claimed_commit=None,
            )

            try:
                content_response = await client.get(
                    f"/repos/{target.owner}/{target.repository}/contents/plugin.toml",
                    params={"ref": target.commit_sha},
                )
                if content_response.status_code == 404:
                    warnings.append("仓库根目录缺少 plugin.toml，请手动填写插件信息")
                else:
                    content_response.raise_for_status()
                    plugin_payload = self._parse_plugin_toml(content_response.json())
            except (
                httpx.HTTPError,
                UnicodeDecodeError,
                ValueError,
                tomllib.TOMLDecodeError,
            ) as error:
                warnings.append(str(error) or "plugin.toml 暂时无法读取")

            license_name = None
            try:
                license_response = await client.get(
                    f"/repos/{target.owner}/{target.repository}/license",
                    params={"ref": target.commit_sha},
                )
                if license_response.status_code != 404:
                    license_response.raise_for_status()
                    license_payload = license_response.json().get("license")
                    license_name = self._bounded_string(
                        license_payload.get("spdx_id")
                        if isinstance(license_payload, dict)
                        else None,
                        100,
                    )
            except (httpx.HTTPError, ValueError):
                warnings.append("当前 commit 的 License 暂时无法读取")

            try:
                workflow_file_response = await client.get(
                    f"/repos/{target.owner}/{target.repository}"
                    "/contents/.github/workflows/verify.yml",
                    params={"ref": target.commit_sha},
                )
                if workflow_file_response.status_code == 404:
                    workflow_status = "missing"
                else:
                    workflow_file_response.raise_for_status()
                    workflow_file = workflow_file_response.json()
                    if (
                        not isinstance(workflow_file, dict)
                        or workflow_file.get("type") != "file"
                    ):
                        raise ValueError(tr('api.auto.repository_preview_service.githubReturnedInvalidVerifyCiFileInformation'))
                    workflow_response = await client.get(
                        f"/repos/{target.owner}/{target.repository}"
                        "/actions/workflows/verify.yml"
                    )
                    if workflow_response.status_code == 404:
                        workflow_status = "disabled"
                    else:
                        workflow_response.raise_for_status()
                        workflow_status = (
                            "available"
                            if workflow_response.json().get("state") == "active"
                            else "disabled"
                        )
            except (httpx.HTTPError, ValueError):
                warnings.append("标准 Verify CI 状态暂时无法读取，不影响手动投稿")

        plugin_id = self._bounded_string(plugin_payload.get("id"), 100)
        plugin_name = self._bounded_string(plugin_payload.get("name"), 100)
        plugin_description = self._bounded_string(
            plugin_payload.get("description"),
            4000,
        )
        repository_description = self._bounded_string(
            repository_payload.get("description"),
            4000,
        )
        short_description = self._bounded_string(
            plugin_payload.get("short_description"),
            255,
        )
        if license_name == "NOASSERTION":
            license_name = None

        expected_plugin_id = target.repository.removeprefix("n.e.k.o_plugin_")
        if plugin_id and plugin_id != expected_plugin_id:
            warnings.append(
                "plugin.toml 的 id 与仓库名后缀不一致，请修复后再提交"
            )

        return RepositoryPreview(
            resolved_commit=target.commit_sha,
            submitted_ref=target.submitted_ref,
            commit_url=target.commit_url,
            plugin_id=plugin_id,
            plugin_name=plugin_name,
            description=plugin_description or repository_description,
            short_description=short_description,
            license_name=license_name,
            workflow_status=workflow_status,
            warnings=warnings,
        )

    @staticmethod
    def _parse_plugin_toml(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError(tr('api.auto.repository_preview_service.githubReturnedInvalidPluginTomlMetadata'))
        size = payload.get("size")
        if not isinstance(size, int) or size < 1 or size > MAX_PLUGIN_TOML_BYTES:
            raise ValueError(tr('api.auto.repository_preview_service.pluginTomlSizeIsInvalidOrExceeds64'))
        if payload.get("type") != "file" or payload.get("encoding") != "base64":
            raise ValueError(tr('api.auto.repository_preview_service.githubReturnedUnsupportedPluginTomlFormat'))
        encoded = payload.get("content")
        if not isinstance(encoded, str):
            raise ValueError(tr('api.auto.repository_preview_service.theContentOfPluginTomlReturnedByGithub2'))
        try:
            decoded = base64.b64decode(encoded)
        except (ValueError, binascii.Error) as error:
            raise ValueError(tr('api.auto.repository_preview_service.theContentOfPluginTomlReturnedByGithub2')) from error
        if len(decoded) > MAX_PLUGIN_TOML_BYTES:
            raise ValueError(tr('api.auto.repository_preview_service.pluginTomlExceeds64KibDecoded'))
        document = tomllib.loads(decoded.decode("utf-8"))
        plugin = document.get("plugin")
        if not isinstance(plugin, dict):
            raise ValueError(tr('api.auto.repository_preview_service.pluginTomlIsMissingPluginConfiguration'))
        return plugin

    @staticmethod
    def _bounded_string(value: Any, max_length: int) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip()
        return normalized if 0 < len(normalized) <= max_length else None


repository_preview_service = GitHubRepositoryPreviewService()


__all__ = [
    "GitHubRepositoryPreviewService",
    "MAX_PLUGIN_TOML_BYTES",
    "repository_preview_service",
]
