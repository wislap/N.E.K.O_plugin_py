from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.routers import submissions as submissions_router
from app.services.repository_target_resolver import VerifiedRepositoryTarget
from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


class FakeTargetResolver:
    def __init__(self, *targets: VerifiedRepositoryTarget):
        self.targets = list(targets)
        self.calls: list[tuple[str, str | None, str | None]] = []

    async def resolve(
        self,
        repo_url: str,
        *,
        submitted_ref: str | None,
        claimed_commit: str | None,
    ) -> VerifiedRepositoryTarget:
        self.calls.append((repo_url, submitted_ref, claimed_commit))
        return self.targets.pop(0)


class FailingTargetResolver:
    async def resolve(
        self,
        repo_url: str,
        *,
        submitted_ref: str | None,
        claimed_commit: str | None,
    ) -> VerifiedRepositoryTarget:
        del repo_url, submitted_ref, claimed_commit
        raise ValueError("GitHub 仓库、分支或 commit 不存在或不可访问")


async def create_draft(client: AsyncClient, owner: str, slug: str) -> dict:
    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner),
        json={
            "repo_url": f"https://github.com/Project-N-E-K-O/n.e.k.o_plugin_{slug}",
            "plugin_name": "Automatic Review Plugin",
            "plugin_slug": slug,
            "description": "Automatic review test plugin.",
        },
    )
    assert response.status_code == 201
    return response.json()


async def list_jobs(
    client: AsyncClient,
    reviewer: str,
    submission_id: int,
    snapshot_id: int,
) -> list[dict]:
    response = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth(reviewer),
    )
    assert response.status_code == 200
    return response.json()


async def test_initial_submission_resolves_an_immutable_commit_and_enqueues_review(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    owner = await create_test_user(db_session, "auto_owner", "auto-owner@example.com")
    reviewer = await create_test_user(db_session, "auto_reviewer", "auto-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    target = VerifiedRepositoryTarget(
        owner="Project-N-E-K-O",
        repository="n.e.k.o_plugin_auto_submit",
        submitted_ref="main",
        commit_sha="a" * 40,
        commit_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_auto_submit/commit/" + "a" * 40,
    )
    resolver = FakeTargetResolver(target)
    monkeypatch.setattr(submissions_router.service, "repository_target_resolver", resolver)
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_submit", True)

    draft = await create_draft(client, owner.username, "auto_submit")
    submitted_response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner.username),
        json={"note": "ready"},
    )

    assert submitted_response.status_code == 200
    submitted = submitted_response.json()
    assert submitted["current_snapshot"]["submitted_ref"] == "main"
    assert submitted["current_snapshot"]["resolved_commit"] == "a" * 40
    assert resolver.calls == [
        (
            "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_auto_submit",
            None,
            None,
        )
    ]
    jobs = await list_jobs(
        client,
        reviewer.username,
        submitted["id"],
        submitted["current_snapshot_id"],
    )
    assert len(jobs) == 1
    assert jobs[0]["status"] == "queued"
    assert jobs[0]["requested_by"] == owner.id


async def test_code_revision_enqueues_but_metadata_only_revision_does_not(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    owner = await create_test_user(db_session, "revision_auto_owner", "revision-auto@example.com")
    reviewer = await create_test_user(db_session, "revision_auto_reviewer", "revision-auto-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    resolver = FakeTargetResolver(
        VerifiedRepositoryTarget(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_auto_revision",
            submitted_ref="main",
            commit_sha="a" * 40,
            commit_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_auto_revision/commit/" + "a" * 40,
        ),
        VerifiedRepositoryTarget(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_auto_revision",
            submitted_ref="feature/fix",
            commit_sha="b" * 40,
            commit_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_auto_revision/commit/" + "b" * 40,
        ),
    )
    monkeypatch.setattr(submissions_router.service, "repository_target_resolver", resolver)
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_submit", False)
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_revision", True)

    draft = await create_draft(client, owner.username, "auto_revision")
    submitted = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner.username),
        json={},
    )
    assert submitted.status_code == 200

    code_revision_response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/revision",
        headers=auth(owner.username),
        json={"submitted_ref": "feature/fix", "note": "code updated"},
    )
    assert code_revision_response.status_code == 200
    code_revision = code_revision_response.json()
    assert code_revision["current_snapshot"]["resolved_commit"] == "b" * 40
    assert len(
        await list_jobs(
            client,
            reviewer.username,
            draft["id"],
            code_revision["current_snapshot_id"],
        )
    ) == 1

    metadata_revision_response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/revision",
        headers=auth(owner.username),
        json={"description": "Description only update", "note": "metadata updated"},
    )
    assert metadata_revision_response.status_code == 200
    metadata_revision = metadata_revision_response.json()
    assert await list_jobs(
        client,
        reviewer.username,
        draft["id"],
        metadata_revision["current_snapshot_id"],
    ) == []
    assert len(resolver.calls) == 2
    assert resolver.calls[1][1:] == ("feature/fix", None)


async def test_automatic_enqueue_can_be_disabled_without_affecting_submission(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    owner = await create_test_user(db_session, "disabled_auto_owner", "disabled-auto@example.com")
    reviewer = await create_test_user(db_session, "disabled_auto_reviewer", "disabled-auto-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    target = VerifiedRepositoryTarget(
        owner="Project-N-E-K-O",
        repository="n.e.k.o_plugin_auto_disabled",
        submitted_ref="main",
        commit_sha="c" * 40,
        commit_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_auto_disabled/commit/" + "c" * 40,
    )
    resolver = FakeTargetResolver(target)
    monkeypatch.setattr(submissions_router.service, "repository_target_resolver", resolver)
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_submit", False)

    draft = await create_draft(client, owner.username, "auto_disabled")
    submitted_response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner.username),
        json={},
    )

    assert submitted_response.status_code == 200
    submitted = submitted_response.json()
    assert len(resolver.calls) == 1
    assert submitted["current_snapshot"]["resolved_commit"] == "c" * 40
    assert await list_jobs(
        client,
        reviewer.username,
        submitted["id"],
        submitted["current_snapshot_id"],
    ) == []


async def test_commit_resolution_failure_keeps_the_submission_as_a_draft(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    owner = await create_test_user(db_session, "resolver_failure_owner", "resolver-failure@example.com")
    monkeypatch.setattr(
        submissions_router.service,
        "repository_target_resolver",
        FailingTargetResolver(),
    )
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_submit", True)

    draft = await create_draft(client, owner.username, "resolver_failure")
    response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner.username),
        json={},
    )

    assert response.status_code == 400
    assert "不存在或不可访问" in response.json()["detail"]
    detail = await client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth(owner.username),
    )
    assert detail.status_code == 200
    assert detail.json()["status"] == "draft"


async def test_revision_flag_disables_only_enqueue_not_commit_resolution(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    owner = await create_test_user(db_session, "revision_disabled_owner", "revision-disabled@example.com")
    reviewer = await create_test_user(db_session, "revision_disabled_reviewer", "revision-disabled-reviewer@example.com")
    await grant_permission(db_session, reviewer, "plugin:review")
    resolver = FakeTargetResolver(
        VerifiedRepositoryTarget(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_revision_disabled",
            submitted_ref="main",
            commit_sha="d" * 40,
            commit_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_revision_disabled/commit/" + "d" * 40,
        ),
        VerifiedRepositoryTarget(
            owner="Project-N-E-K-O",
            repository="n.e.k.o_plugin_revision_disabled",
            submitted_ref="feature/new-code",
            commit_sha="e" * 40,
            commit_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_revision_disabled/commit/" + "e" * 40,
        ),
    )
    monkeypatch.setattr(submissions_router.service, "repository_target_resolver", resolver)
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_submit", False)
    monkeypatch.setattr(submissions_router.service, "auto_enqueue_on_revision", False)

    draft = await create_draft(client, owner.username, "revision_disabled")
    submitted = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth(owner.username),
        json={},
    )
    assert submitted.status_code == 200
    revision = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/revision",
        headers=auth(owner.username),
        json={"submitted_ref": "feature/new-code"},
    )

    assert revision.status_code == 200
    revised = revision.json()
    assert revised["current_snapshot"]["submitted_ref"] == "feature/new-code"
    assert revised["current_snapshot"]["resolved_commit"] == "e" * 40
    assert len(resolver.calls) == 2
    assert await list_jobs(
        client,
        reviewer.username,
        draft["id"],
        revised["current_snapshot_id"],
    ) == []
