from __future__ import annotations
from app.i18n import tr

from dataclasses import dataclass
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.core.git import GITHUB_SHA1_COMMIT
from app.utils.plugin_validator import parse_github_repository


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
        api_base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.token = token if token is not None else settings.GITHUB_TOKEN
        self.api_base_url = api_base_url or settings.GITHUB_API_BASE_URL
        self.transport = transport

    async def resolve(
        self,
        repo_url: str,
        *,
        submitted_ref: str | None,
        claimed_commit: str | None,
    ) -> VerifiedRepositoryTarget:
        owner, repository = self.parse_repository(repo_url)
        claimed = (claimed_commit or "").strip().lower()
        if claimed and not GITHUB_SHA1_COMMIT.fullmatch(claimed):
            raise ValueError(tr('api.auto.repository_target_resolver.resolvedCommitMustBeTheFull40Bit'))

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "N.E.K.O-Plugin-Market",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        try:
            async with httpx.AsyncClient(
                base_url=self.api_base_url,
                headers=headers,
                timeout=httpx.Timeout(settings.GITHUB_API_TIMEOUT_SECONDS),
                transport=self.transport,
            ) as client:
                ref = (submitted_ref or "").strip()
                if not claimed and not ref:
                    repository_response = await client.get(f"/repos/{owner}/{repository}")
                    repository_response.raise_for_status()
                    ref = str(repository_response.json().get("default_branch") or "").strip()
                    if not ref:
                        raise ValueError(tr('api.auto.repository_target_resolver.githubRepositoryMissingDefaultBranch'))

                selector = ref or claimed
                commit_response = await client.get(
                    f"/repos/{owner}/{repository}/commits/{quote(selector, safe='')}"
                )
                commit_response.raise_for_status()
                payload = commit_response.json()
        except ValueError:
            raise
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise ValueError(tr('api.auto.repository_target_resolver.theGithubRepositoryBranchOrCommitDoesNot')) from error
            if error.response.status_code == 429:
                raise ValueError(tr('api.auto.repository_target_resolver.githubApiRequestQuotaHasBeenExhaustedPlease')) from error
            raise ValueError(tr('api.auto.repository_target_resolver.githubCommitParsingTemporarilyFailed2')) from error
        except httpx.HTTPError as error:
            raise ValueError(tr('api.auto.repository_target_resolver.githubCommitParsingTemporarilyFailed2')) from error

        commit_sha = str(payload.get("sha") or "").strip().lower()
        if not GITHUB_SHA1_COMMIT.fullmatch(commit_sha):
            raise ValueError(tr('api.auto.repository_target_resolver.githubReturnedAnInvalidCommit'))
        if claimed and commit_sha != claimed:
            raise ValueError(tr('api.auto.repository_target_resolver.theCommitReturnedByGithubIsInconsistentWith'))

        canonical_ref = ref or commit_sha
        return VerifiedRepositoryTarget(
            owner=owner,
            repository=repository,
            submitted_ref=canonical_ref,
            commit_sha=commit_sha,
            commit_url=f"https://github.com/{owner}/{repository}/commit/{commit_sha}",
        )

    @staticmethod
    def parse_repository(repo_url: str) -> tuple[str, str]:
        repository = parse_github_repository(repo_url)
        return repository.owner, repository.repository


repository_target_resolver = GitHubRepositoryTargetResolver()
