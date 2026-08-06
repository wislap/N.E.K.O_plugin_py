from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio

from app.routers import submissions as submissions_router
from app.services.submission_review_service import SubmissionReviewService

from tests.test_issue_35_concurrency import (
    ConcurrentMarket,
    auth,
    concurrent_market,
    create_draft,
)


pytestmark = pytest.mark.asyncio


@pytest.fixture()
def fresh_submission_service() -> Iterator[None]:
    original_service = submissions_router.service
    submissions_router.service = SubmissionReviewService()
    try:
        yield
    finally:
        submissions_router.service = original_service


@pytest_asyncio.fixture()
async def isolated_concurrent_market(
    fresh_submission_service,
    concurrent_market: ConcurrentMarket,
) -> AsyncIterator[ConcurrentMarket]:
    yield concurrent_market


async def test_concurrent_revisions_from_one_snapshot_create_one_successor(
    isolated_concurrent_market: ConcurrentMarket,
):
    concurrent_market = isolated_concurrent_market
    draft = await create_draft(concurrent_market, "revision_once")
    submitted_response = await concurrent_market.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth("issue35-owner"),
        json={"note": "Ready for concurrent revisions."},
    )
    assert submitted_response.status_code == 200, submitted_response.text
    submitted = submitted_response.json()

    responses = await asyncio.gather(
        *(
            concurrent_market.client.post(
                f"/api/v1/review/submissions/{draft['id']}/revision",
                headers=auth("issue35-owner"),
                json={
                    "base_snapshot_id": submitted["current_snapshot_id"],
                    "note": f"Concurrent revision {index}.",
                    "description": f"Description from concurrent revision {index}.",
                },
            )
            for index in range(2)
        )
    )

    assert sorted(response.status_code for response in responses) == [200, 409]

    detail = await concurrent_market.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth("issue35-owner"),
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "submitted"
    assert [snapshot["revision_number"] for snapshot in body["snapshots"]] == [1, 2]
    assert body["current_snapshot_id"] == body["snapshots"][-1]["id"]
    revision_events = [
        event
        for event in body["events"]
        if event["event_type"] == "draft_updated"
    ]
    assert len(revision_events) == 1
    assert revision_events[0]["payload"]["revision_number"] == 2

    stale_retry = await concurrent_market.client.post(
        f"/api/v1/review/submissions/{draft['id']}/revision",
        headers=auth("issue35-owner"),
        json={
            "base_snapshot_id": submitted["current_snapshot_id"],
            "note": "Retry the losing request.",
            "description": "A stale retry must not create revision three.",
        },
    )
    assert stale_retry.status_code == 409


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#42: concurrent review start "
        "creates two open review cases"
    ),
)
async def test_concurrent_review_start_reuses_one_open_case(
    isolated_concurrent_market: ConcurrentMarket,
):
    concurrent_market = isolated_concurrent_market
    draft = await create_draft(concurrent_market, "review_start_once")
    submitted = await concurrent_market.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=auth("issue35-owner"),
        json={"note": "Ready for concurrent review start."},
    )
    assert submitted.status_code == 200, submitted.text

    responses = await asyncio.gather(
        *(
            concurrent_market.client.post(
                f"/api/v1/admin/review/submissions/{draft['id']}/start",
                headers=auth("issue35-reviewer"),
                json={"note": f"Concurrent review start {index}."},
            )
            for index in range(2)
        )
    )

    status_codes = sorted(response.status_code for response in responses)
    assert status_codes in ([200, 200], [200, 409])
    case_ids = {
        response.json()["current_review_case_id"]
        for response in responses
        if response.status_code == 200
    }

    detail = await concurrent_market.client.get(
        f"/api/v1/review/submissions/{draft['id']}",
        headers=auth("issue35-owner"),
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    open_cases = [
        review_case
        for review_case in body["review_cases"]
        if review_case["status"] == "open"
    ]
    review_started_events = [
        event for event in body["events"] if event["event_type"] == "review_started"
    ]

    assert len(case_ids) == 1
    assert len(open_cases) == 1
    assert len(review_started_events) == 1
