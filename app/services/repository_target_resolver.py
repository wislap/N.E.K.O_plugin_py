from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urlparse

import httpx

from app.core.config import settings


FULL_GIT_COMMIT = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True)
class VerifiedRepositoryTarget:
    owner: str
    repository: str
    submitted_ref: str
    commit_sha: str
    commit_url: str


class GitHubRepositoryTargetResolver:
    """Resolve a user-facing Git ref to an immutable GitHub commit."""

    def __init__(
        self,
        *,
        token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.token = token if token is not None else settings.GITHUB_TOKEN
        self.transport = transport

    async def resolve(
        self,
        repo_url: str,
        *,
        submitted_ref: str | None,
        claimed_commit: str | None,
    ) -> VerifiedRepositoryTarget:
        owner, repository = self._parse_repository(repo_url)
        claimed = (claimed_commit or "").strip().lower()
        if claimed and not FULL_GIT_COMMIT.fullmatch(claimed):
            raise ValueError("resolved_commit 必须是完整的 40 位 Git commit")

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "N.E.K.O-Plugin-Market",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        try:
            async with httpx.AsyncClient(
                base_url="https://api.github.com",
                headers=headers,
                timeout=httpx.Timeout(10.0),
                transport=self.transport,
            ) as client:
                ref = (submitted_ref or "").strip()
                if not claimed and not ref:
                    repository_response = await client.get(f"/repos/{owner}/{repository}")
                    repository_response.raise_for_status()
                    ref = str(repository_response.json().get("default_branch") or "").strip()
                    if not ref:
                        raise ValueError("GitHub 仓库缺少默认分支")

                selector = claimed or ref
                commit_response = await client.get(
                    f"/repos/{owner}/{repository}/commits/{quote(selector, safe='')}"
                )
                commit_response.raise_for_status()
                payload = commit_response.json()
        except ValueError:
            raise
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise ValueError("GitHub 仓库、分支或 commit 不存在或不可访问") from error
            raise ValueError("GitHub commit 解析暂时失败") from error
        except httpx.HTTPError as error:
            raise ValueError("GitHub commit 解析暂时失败") from error

        commit_sha = str(payload.get("sha") or "").strip().lower()
        if not FULL_GIT_COMMIT.fullmatch(commit_sha):
            raise ValueError("GitHub 返回了无效的 commit")
        if claimed and commit_sha != claimed:
            raise ValueError("GitHub 返回的 commit 与提交值不一致")

        canonical_ref = ref or commit_sha
        return VerifiedRepositoryTarget(
            owner=owner,
            repository=repository,
            submitted_ref=canonical_ref,
            commit_sha=commit_sha,
            commit_url=f"https://github.com/{owner}/{repository}/commit/{commit_sha}",
        )

    @staticmethod
    def _parse_repository(repo_url: str) -> tuple[str, str]:
        parsed = urlparse(repo_url)
        if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
            raise ValueError("自动审核仅支持标准 GitHub HTTPS 仓库地址")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("GitHub 仓库地址不能包含凭据、查询参数或 fragment")
        parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(parts) != 2:
            raise ValueError("GitHub 仓库地址必须精确指向 owner/repository")
        owner, repository = parts[0], parts[1].removesuffix(".git")
        if not owner or not repository:
            raise ValueError("GitHub 仓库地址无效")
        return owner, repository


repository_target_resolver = GitHubRepositoryTargetResolver()
