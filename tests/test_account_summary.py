from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import utc_now
from app.models.plugin_submission import (
    PluginReviewEvent,
    PluginSubmission,
    ReviewDecision,
    ReviewEventType,
    SubmissionStatus,
)
from app.models.user_plugin_install import UserPluginInstall
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


async def test_account_summary_rejects_missing_internal_token(client: AsyncClient):
    response = await client.get("/api/v1/internal/account-summary/by-ory-subject/test:owner")

    assert response.status_code == 403


async def test_account_summary_rejects_invalid_internal_token(client: AsyncClient):
    response = await client.get(
        "/api/v1/internal/account-summary/by-ory-subject/test:owner",
        headers={"x-internal-token": "not-the-shared-token"},
    )

    assert response.status_code == 403


async def test_account_summary_returns_market_activity(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    user = await create_test_user(db_session, username="owner")
    user.display_name = "Owner Cat"
    user.created_at = utc_now() - timedelta(days=8)
    plugin = await make_plugin(author=user, slug="orbit-tools", name="Orbit Tools")
    plugin.download_count = 12
    plugin.likes = 5
    plugin.published_at = utc_now() - timedelta(days=2)
    db_session.add(
        UserPluginInstall(
            user_id=user.id,
            plugin_id=plugin.id,
            version="1.0.0",
            last_seen_at=utc_now(),
        )
    )
    db_session.add_all(
        [
            PluginSubmission(author_id=user.id, status=SubmissionStatus.DRAFT),
            PluginSubmission(author_id=user.id, status=SubmissionStatus.IN_REVIEW),
            PluginSubmission(
                author_id=user.id,
                status=SubmissionStatus.CLOSED,
                decision=ReviewDecision.REJECTED,
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["market_user"]["username"] == "owner"
    assert body["market_user"]["display_name"] == "Owner Cat"
    assert body["market_user"]["member_days"] >= 9
    assert body["creator"]["published_plugins"] == 1
    assert body["creator"]["total_downloads"] == 12
    assert body["creator"]["total_likes"] == 5
    assert body["creator"]["latest_plugin"]["slug"] == "orbit-tools"
    assert body["library"]["installed_plugins"] == 1
    assert [item["id"] for item in body["attention"]] == [
        "market-submissions-rejected",
        "market-submissions-draft",
        "market-submissions-pending",
    ]


async def test_account_summary_versions_attention_from_the_latest_matching_review_event(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(db_session, username="attention-owner")
    submitted_at = utc_now() - timedelta(hours=3)
    review_started_at = utc_now() - timedelta(hours=2)
    submission = PluginSubmission(
        author_id=user.id,
        status=SubmissionStatus.IN_REVIEW,
        submitted_at=submitted_at,
    )
    db_session.add(submission)
    await db_session.flush()
    db_session.add_all(
        [
            PluginReviewEvent(
                submission_id=submission.id,
                event_type=ReviewEventType.SUBMITTED,
                created_at=submitted_at,
            ),
            PluginReviewEvent(
                submission_id=submission.id,
                event_type=ReviewEventType.REVIEW_STARTED,
                created_at=review_started_at,
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 200
    pending = next(
        item for item in response.json()["attention"]
        if item["id"] == "market-submissions-pending"
    )
    assert pending["occurred_at"] == review_started_at.isoformat()
    assert pending["occurrence_key"].startswith("market-submissions-pending:")
    assert pending["dismissible"] is True

    repeated = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )
    repeated_pending = next(
        item for item in repeated.json()["attention"]
        if item["id"] == "market-submissions-pending"
    )
    assert repeated_pending["occurrence_key"] == pending["occurrence_key"]

    reopened_at = utc_now() - timedelta(hours=1)
    db_session.add(
        PluginReviewEvent(
            submission_id=submission.id,
            event_type=ReviewEventType.REOPENED,
            created_at=reopened_at,
        )
    )
    await db_session.commit()

    changed = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )
    changed_pending = next(
        item for item in changed.json()["attention"]
        if item["id"] == "market-submissions-pending"
    )
    assert changed_pending["occurred_at"] == reopened_at.isoformat()
    assert changed_pending["occurrence_key"] != pending["occurrence_key"]

    resubmitted_at = utc_now()
    db_session.add(
        PluginReviewEvent(
            submission_id=submission.id,
            event_type=ReviewEventType.DRAFT_UPDATED,
            created_at=resubmitted_at,
        )
    )
    await db_session.commit()

    resubmitted = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )
    resubmitted_pending = next(
        item for item in resubmitted.json()["attention"]
        if item["id"] == "market-submissions-pending"
    )
    assert resubmitted_pending["occurred_at"] == resubmitted_at.isoformat()
    assert resubmitted_pending["occurrence_key"] != changed_pending["occurrence_key"]


async def test_account_summary_changes_attention_version_when_membership_changes_at_same_count(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(db_session, username="membership-owner")
    occurred_at = utc_now() - timedelta(days=1)
    original = PluginSubmission(
        author_id=user.id,
        status=SubmissionStatus.DRAFT,
        created_at=occurred_at,
        updated_at=occurred_at,
    )
    db_session.add(original)
    await db_session.commit()

    first = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )
    first_draft = next(
        item for item in first.json()["attention"]
        if item["id"] == "market-submissions-draft"
    )

    original.status = SubmissionStatus.CLOSED
    original.decision = ReviewDecision.APPROVED
    db_session.add(
        PluginSubmission(
            author_id=user.id,
            status=SubmissionStatus.DRAFT,
            created_at=occurred_at,
            updated_at=occurred_at,
        )
    )
    await db_session.commit()

    second = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )
    second_draft = next(
        item for item in second.json()["attention"]
        if item["id"] == "market-submissions-draft"
    )

    assert first_draft["occurred_at"] == second_draft["occurred_at"]
    assert first_draft["occurrence_key"] != second_draft["occurrence_key"]


async def test_account_summary_returns_404_for_unknown_subject(client: AsyncClient):
    response = await client.get(
        "/api/v1/internal/account-summary/by-ory-subject/missing-subject",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 404


async def test_account_summary_does_not_expose_soft_deleted_market_user(
    client: AsyncClient,
    db_session: AsyncSession,
):
    user = await create_test_user(db_session, username="deleted-owner")
    user.deleted_at = utc_now()
    await db_session.commit()

    response = await client.get(
        f"/api/v1/internal/account-summary/by-ory-subject/{user.ory_subject}",
        headers={"x-internal-token": settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN},
    )

    assert response.status_code == 404
