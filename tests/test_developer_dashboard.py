import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmission, ReviewDecision, SubmissionStatus
from app.models.version import Version
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def test_developer_dashboard_is_bounded_and_excludes_terminal_rejections_from_actions(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    owner = await create_test_user(
        db_session,
        "dashboard-owner",
        "dashboard-owner@example.com",
    )
    plugin = await make_plugin(
        author=owner,
        slug="dashboard-plugin",
        name="Dashboard Plugin",
    )
    plugin.download_count = 1284
    plugin.likes = 43
    rejected = PluginSubmission(
        author_id=owner.id,
        status=SubmissionStatus.CLOSED,
        decision=ReviewDecision.REJECTED,
    )
    db_session.add_all(
        [
            Version(
                plugin_id=plugin.id,
                version="1.6.0",
                channel="stable",
                is_latest=True,
                package_url="https://example.com/stable.neko",
                package_sha256="a" * 64,
                verification_status="passed",
            ),
            Version(
                plugin_id=plugin.id,
                version="1.7.0-beta.1",
                channel="beta",
                is_latest=True,
                package_url="https://example.com/beta.neko",
                package_sha256="b" * 64,
                verification_status="unverified",
            ),
            rejected,
            *[
                PluginSubmission(
                    author_id=owner.id,
                    status=SubmissionStatus.DRAFT,
                )
                for _ in range(6)
            ],
        ]
    )
    await db_session.commit()

    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner.username),
        json={
            "repo_url": "https://github.com/example/n.e.k.o_plugin_draft",
            "plugin_name": "Draft Plugin",
            "plugin_slug": "draft",
            "description": "A dashboard action.",
            "zone_slug": "tools",
            "tags": ["tool"],
            "submitted_ref": "main",
            "resolved_commit": "c" * 40,
            "commit_url": f"https://github.com/example/n.e.k.o_plugin_draft/commit/{'c' * 40}",
            "license_name": "MIT",
        },
    )
    assert draft.status_code == 201, draft.text

    response = await client.get(
        "/api/v1/me/developer-dashboard",
        headers=auth(owner.username),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["metrics"] == {
        "published_plugins": 1,
        "total_downloads": 1284,
        "total_likes": 43,
    }
    assert body["action_total"] == 7
    assert body["action_total_capped"] is False
    assert len(body["actions"]) == 5
    assert {item["status"] for item in body["actions"]} == {"draft"}
    assert rejected.id not in {item["id"] for item in body["actions"]}
    assert set(body) == {
        "metrics",
        "action_total",
        "action_total_capped",
        "actions",
    }

    plugins_response = await client.get(
        "/api/v1/me/developer-dashboard/plugins",
        headers=auth(owner.username),
    )
    assert plugins_response.status_code == 200
    plugins = plugins_response.json()
    assert len(plugins) == 1
    assert plugins[0]["stable_version"]["version"] == "1.6.0"
    assert plugins[0]["stable_version"]["verification_status"] == "passed"
    assert plugins[0]["beta_version"]["version"] == "1.7.0-beta.1"

    db_session.add_all(
        [
            PluginSubmission(
                author_id=owner.id,
                status=SubmissionStatus.SUBMITTED,
            )
            for _ in range(101)
        ]
    )
    await db_session.commit()

    capped = await client.get(
        "/api/v1/me/developer-dashboard",
        headers=auth(owner.username),
    )
    assert capped.status_code == 200
    capped_body = capped.json()
    assert capped_body["action_total"] == 7
    assert capped_body["action_total_capped"] is True
