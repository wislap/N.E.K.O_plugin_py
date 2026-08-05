from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


def draft_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "repo_url": "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_payload_limits",
        "plugin_name": "Payload Limits",
        "plugin_slug": "payload_limits",
        "description": "A bounded submission payload.",
    }
    payload.update(overrides)
    return payload


async def test_submission_request_body_larger_than_256_kib_returns_413(
    client: AsyncClient,
):
    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={
            "Authorization": "Bearer test-ory-token:payload-limit-owner",
            "Content-Type": "application/json",
        },
        content=b'{"padding":"' + (b"x" * 262_145) + b'"}',
    )

    assert response.status_code == 413
    assert response.json() == {
        "detail": {
            "code": "request_body_too_large",
            "message": "请求体不能超过 262144 字节",
            "max_bytes": 262_144,
        }
    }
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-request-id"].startswith("req-")


async def test_chunked_submission_request_body_larger_than_256_kib_returns_413(
    client: AsyncClient,
):
    async def body_chunks():
        yield b'{"padding":"'
        for _ in range(257):
            yield b"x" * 1_024
        yield b'"}'

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={
            "Authorization": "Bearer test-ory-token:payload-limit-owner",
            "Content-Type": "application/json",
        },
        content=body_chunks(),
    )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "request_body_too_large"


async def test_submission_description_larger_than_20_000_characters_returns_422(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "payload_description_owner",
        "payload-description-owner@example.com",
    )

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer test-ory-token:{owner.username}"},
        json=draft_payload(description="x" * 20_001),
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "description"]


@pytest.mark.parametrize(
    "tags",
    [
        pytest.param([f"tag-{index}" for index in range(33)], id="tag-count"),
        pytest.param(["x" * 51], id="tag-length"),
        pytest.param(["x" * 50 for _ in range(21)], id="tag-total-length"),
    ],
)
async def test_submission_tags_have_count_and_character_budgets(
    client: AsyncClient,
    db_session: AsyncSession,
    tags: list[str],
):
    owner = await create_test_user(
        db_session,
        "payload_tags_owner",
        "payload-tags-owner@example.com",
    )

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer test-ory-token:{owner.username}"},
        json=draft_payload(tags=tags),
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "tags"]


def metadata_at_depth(depth: int) -> dict[str, object]:
    root: dict[str, object] = {}
    cursor = root
    for _ in range(depth - 1):
        child: dict[str, object] = {}
        cursor["child"] = child
        cursor = child
    cursor["value"] = True
    return root


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param(metadata_at_depth(9), id="depth"),
        pytest.param({str(index): index for index in range(1_000)}, id="nodes"),
        pytest.param({"blob": "x" * 65_536}, id="encoded-size"),
    ],
)
async def test_submission_metadata_has_depth_node_and_size_budgets(
    client: AsyncClient,
    db_session: AsyncSession,
    metadata: dict[str, object],
):
    owner = await create_test_user(
        db_session,
        "payload_metadata_owner",
        "payload-metadata-owner@example.com",
    )

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer test-ory-token:{owner.username}"},
        json=draft_payload(metadata=metadata),
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "metadata"]


async def test_submission_content_has_one_combined_character_budget(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "payload_total_owner",
        "payload-total-owner@example.com",
    )

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer test-ory-token:{owner.username}"},
        json=draft_payload(
            description="x" * 20_000,
            tags=["x" * 50 for _ in range(20)],
            metadata={"blob": "x" * 58_990},
        ),
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body"]


async def test_submission_accepts_values_at_the_documented_payload_boundaries(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "payload_boundary_owner",
        "payload-boundary-owner@example.com",
    )

    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer test-ory-token:{owner.username}"},
        json=draft_payload(
            description="x" * 20_000,
            tags=["x" * 50 for _ in range(20)],
            metadata={"blob": "x" * 58_989},
        ),
    )

    assert response.status_code == 201


async def test_combined_budget_applies_after_partial_updates_and_revisions(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "payload_merged_total_owner",
        "payload-merged-total-owner@example.com",
    )
    headers = {"Authorization": f"Bearer test-ory-token:{owner.username}"}
    created = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=headers,
        json=draft_payload(description="x" * 20_000),
    )
    assert created.status_code == 201
    submission = created.json()

    oversized_update = await client.put(
        f"/api/v1/review/submissions/{submission['id']}/draft",
        headers=headers,
        json={"metadata": {"blob": "x" * 59_990}},
    )
    assert oversized_update.status_code == 422
    assert oversized_update.json()["detail"] == {
        "code": "submission_content_too_large",
        "message": "description、tags 与 metadata 总字符数不能超过 80000",
        "max_chars": 80_000,
    }

    submitted = await client.post(
        f"/api/v1/review/submissions/{submission['id']}/submit",
        headers=headers,
        json={"note": "ready"},
    )
    assert submitted.status_code == 200

    oversized_revision = await client.post(
        f"/api/v1/review/submissions/{submission['id']}/revision",
        headers=headers,
        json={
            "base_snapshot_id": submitted.json()["current_snapshot_id"],
            "note": "too much metadata in aggregate",
            "metadata": {"blob": "x" * 59_990},
        },
    )
    assert oversized_revision.status_code == 422
    assert oversized_revision.json()["detail"]["code"] == (
        "submission_content_too_large"
    )


async def test_payload_limits_apply_to_draft_updates_and_revisions(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "payload_mutation_owner",
        "payload-mutation-owner@example.com",
    )
    headers = {"Authorization": f"Bearer test-ory-token:{owner.username}"}
    created = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=headers,
        json=draft_payload(),
    )
    assert created.status_code == 201
    submission = created.json()

    oversized_update = await client.put(
        f"/api/v1/review/submissions/{submission['id']}/draft",
        headers=headers,
        json={"description": "x" * 20_001},
    )
    assert oversized_update.status_code == 422, oversized_update.text
    assert oversized_update.json()["detail"][0]["loc"] == ["body", "description"]

    submitted = await client.post(
        f"/api/v1/review/submissions/{submission['id']}/submit",
        headers=headers,
        json={"note": "ready"},
    )
    assert submitted.status_code == 200

    oversized_revision = await client.post(
        f"/api/v1/review/submissions/{submission['id']}/revision",
        headers=headers,
        json={
            "base_snapshot_id": submitted.json()["current_snapshot_id"],
            "note": "metadata is too deep",
            "metadata": metadata_at_depth(9),
        },
    )
    assert oversized_revision.status_code == 422, oversized_revision.text
    assert oversized_revision.json()["detail"][0]["loc"] == ["body", "metadata"]
