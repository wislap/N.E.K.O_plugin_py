from __future__ import annotations

import base64

import httpx
import pytest
import respx
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_test_user, login

pytestmark = pytest.mark.asyncio


async def test_author_can_preview_bounded_repository_metadata_without_cloning(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "preview_author",
        "preview-author@example.com",
    )
    token = await login(client, author.username)
    commit_sha = "a" * 40
    plugin_toml = b'''[plugin]
id = "lifekit"
name = "LifeKit"
description = "Location-based life services"
short_description = "Weather and travel helper"
keywords = ["weather", "travel"]
'''

    with respx.mock(assert_all_called=True) as github:
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_lifekit"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "default_branch": "main",
                    "private": False,
                    "description": "Repository fallback description",
                },
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_lifekit/commits/main"
        ).mock(return_value=httpx.Response(200, json={"sha": commit_sha}))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_lifekit/contents/plugin.toml",
            params={"ref": commit_sha},
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "type": "file",
                    "size": len(plugin_toml),
                    "encoding": "base64",
                    "content": base64.b64encode(plugin_toml).decode(),
                },
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_lifekit/license",
            params={"ref": commit_sha},
        ).mock(
            return_value=httpx.Response(
                200,
                json={"license": {"spdx_id": "MIT"}},
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_lifekit/contents/.github/workflows/verify.yml",
            params={"ref": commit_sha},
        ).mock(
            return_value=httpx.Response(
                200,
                json={"type": "file", "size": 1024},
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_lifekit/actions/workflows/verify.yml"
        ).mock(return_value=httpx.Response(200, json={"state": "active"}))

        response = await client.post(
            "/api/v1/review/submissions/repository-preview",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "repo_url": "https://github.com/alice/n.e.k.o_plugin_lifekit",
                "submitted_ref": None,
            },
        )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "resolved_commit": commit_sha,
        "submitted_ref": "main",
        "commit_url": (
            "https://github.com/alice/n.e.k.o_plugin_lifekit/commit/" + commit_sha
        ),
        "plugin_id": "lifekit",
        "plugin_name": "LifeKit",
        "description": "Location-based life services",
        "short_description": "Weather and travel helper",
        "license_name": "MIT",
        "workflow_status": "available",
        "warnings": [],
    }


async def test_invalid_plugin_toml_degrades_to_manual_fields_instead_of_failing(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "fallback_preview_author",
        "fallback-preview-author@example.com",
    )
    token = await login(client, author.username)
    commit_sha = "b" * 40
    invalid_toml = b"\xff\xfe"

    with respx.mock(assert_all_called=True) as github:
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_fallback"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "default_branch": "main",
                    "private": False,
                    "description": "Use this repository description",
                },
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_fallback/commits/main"
        ).mock(return_value=httpx.Response(200, json={"sha": commit_sha}))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_fallback/contents/plugin.toml",
            params={"ref": commit_sha},
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "type": "file",
                    "size": len(invalid_toml),
                    "encoding": "base64",
                    "content": base64.b64encode(invalid_toml).decode(),
                },
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_fallback/license",
            params={"ref": commit_sha},
        ).mock(return_value=httpx.Response(404))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_fallback/contents/.github/workflows/verify.yml",
            params={"ref": commit_sha},
        ).mock(return_value=httpx.Response(404))
        response = await client.post(
            "/api/v1/review/submissions/repository-preview",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "repo_url": "https://github.com/alice/n.e.k.o_plugin_fallback",
                "submitted_ref": None,
            },
        )

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["plugin_name"] is None
    assert preview["description"] == "Use this repository description"
    assert preview["workflow_status"] == "missing"
    assert preview["warnings"]


async def test_preview_does_not_claim_current_workflow_for_a_commit_without_it(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "historical_preview_author",
        "historical-preview-author@example.com",
    )
    token = await login(client, author.username)
    commit_sha = "c" * 40

    with respx.mock(assert_all_called=False) as github:
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_history"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "default_branch": "main",
                    "private": False,
                    "description": "Historical plugin",
                },
            )
        )
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_history/commits/v1"
        ).mock(return_value=httpx.Response(200, json={"sha": commit_sha}))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_history/contents/plugin.toml",
            params={"ref": commit_sha},
        ).mock(return_value=httpx.Response(404))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_history/license",
            params={"ref": commit_sha},
        ).mock(return_value=httpx.Response(404))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_history/contents/.github/workflows/verify.yml",
            params={"ref": commit_sha},
        ).mock(return_value=httpx.Response(404))
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_history/actions/workflows/verify.yml"
        ).mock(return_value=httpx.Response(200, json={"state": "active"}))

        response = await client.post(
            "/api/v1/review/submissions/repository-preview",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "repo_url": "https://github.com/alice/n.e.k.o_plugin_history",
                "submitted_ref": "v1",
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["resolved_commit"] == commit_sha
    assert response.json()["workflow_status"] == "missing"


async def test_private_repository_preview_is_rejected_before_reading_contents(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "private_preview_author",
        "private-preview-author@example.com",
    )
    token = await login(client, author.username)

    with respx.mock(assert_all_called=True) as github:
        github.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_private"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "default_branch": "main",
                    "private": True,
                    "description": "must not be exposed",
                },
            )
        )
        response = await client.post(
            "/api/v1/review/submissions/repository-preview",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "repo_url": "https://github.com/alice/n.e.k.o_plugin_private",
                "submitted_ref": None,
            },
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "仓库预览仅支持公开 GitHub 仓库"
