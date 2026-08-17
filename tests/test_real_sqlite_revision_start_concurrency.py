from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest
from sqlalchemy import select

from app.core import security as security_module
from app.models import (
    Notification,
    Plugin,
    PluginReviewCase,
    PluginReviewEvent,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewCaseStatus,
    ReviewDecision,
    ReviewEventType,
    ReviewJob,
    SubmissionStatus,
    User,
)
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    real_sqlite_market,  # noqa: F401
)

pytestmark = pytest.mark.asyncio

AUTHOR_TOKEN = "revision-start-author-token"
REVIEWER_TOKEN = "revision-start-reviewer-token"
AUTHOR_AUTH_USER_ID = "auth-revision-start-author"
REVIEWER_AUTH_USER_ID = "auth-revision-start-reviewer"


class RevisionStartSnapshotTorn(AssertionError):
    """GitHub #72's exact Rev2/current-case-on-Rev1 durable state."""


class _ExternalAuthArrivalGate:
    """The only race seam: both public requests reach external Auth together."""

    def __init__(self) -> None:
        self.armed = False
        self.arrivals: list[str] = []
        self.released_arrivals: frozenset[str] | None = None
        self._barrier = asyncio.Barrier(2)

    def arm(self) -> None:
        assert not self.armed
        self.arrivals.clear()
        self.released_arrivals = None
        self.armed = True

    async def observe(self, token: str) -> None:
        if not self.armed or token not in {AUTHOR_TOKEN, REVIEWER_TOKEN}:
            return
        self.arrivals.append(token)
        await asyncio.wait_for(self._barrier.wait(), timeout=5)
        self.released_arrivals = frozenset(self.arrivals)
        self.armed = False


def _claims(auth_user_id: str, username: str) -> dict:
    return {
        "active": True,
        "sub": auth_user_id,
        "scope": "openid email profile",
        "client_id": "neko-plugin-market-web-dev",
        "ext": {
            "sub": auth_user_id,
            "auth_user_id": auth_user_id,
            "identity_id": f"kratos-{auth_user_id}",
            "email": f"{username}@example.test",
            "email_verified": True,
            "name": username,
            "preferred_username": username,
        },
    }


def _install_external_auth(monkeypatch) -> _ExternalAuthArrivalGate:
    gate = _ExternalAuthArrivalGate()
    introspections = {
        AUTHOR_TOKEN: _claims(AUTHOR_AUTH_USER_ID, "revision-start-author"),
        REVIEWER_TOKEN: _claims(REVIEWER_AUTH_USER_ID, "revision-start-reviewer"),
    }

    async def fake_introspect(token: str) -> dict:
        await gate.observe(token)
        return introspections.get(token, {"active": False})

    async def fake_fetch_access(auth_user_id: str | None) -> set[str]:
        if auth_user_id == REVIEWER_AUTH_USER_ID:
            return {"plugin:review"}
        return set()

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)
    monkeypatch.setattr(
        security_module.auth_authorization_service,
        "_fetch_access",
        fake_fetch_access,
    )
    return gate


@dataclass(frozen=True)
class _Fixture:
    submission_id: int
    revision_one_id: int
    revision_body: dict
    author_headers: dict[str, str]
    reviewer_headers: dict[str, str]


async def _create_submitted(system: RealSqliteMarket, *, slug: str) -> _Fixture:
    author_headers = authorization(AUTHOR_TOKEN)
    reviewer_headers = authorization(REVIEWER_TOKEN)
    draft = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=author_headers,
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{slug}",
            "plugin_name": "Revision Start Race",
            "plugin_slug": slug,
            "description": "Revision one before the review-start race.",
            "submitted_ref": "main",
            "resolved_commit": "7" * 40,
        },
    )
    assert draft.status_code == 201, draft.text
    submission_id = draft.json()["id"]
    submitted = await system.client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=author_headers,
        json={"note": "Ready for the revision/start serialization check."},
    )
    assert submitted.status_code == 200, submitted.text
    revision_one_id = submitted.json()["current_snapshot_id"]
    return _Fixture(
        submission_id=submission_id,
        revision_one_id=revision_one_id,
        revision_body={
            "base_snapshot_id": revision_one_id,
            "description": "Revision two crosses the review start operation.",
            "note": "Publish metadata-only Revision 2.",
        },
        author_headers=author_headers,
        reviewer_headers=reviewer_headers,
    )


async def _revise(system: RealSqliteMarket, fixture: _Fixture):
    return await system.client.post(
        f"/api/v1/review/submissions/{fixture.submission_id}/revision",
        headers=fixture.author_headers,
        json=fixture.revision_body,
    )


async def _start(system: RealSqliteMarket, fixture: _Fixture):
    return await system.client.post(
        f"/api/v1/admin/review/submissions/{fixture.submission_id}/start",
        headers=fixture.reviewer_headers,
        json={"note": "Start review while the author publishes Revision 2."},
    )


@dataclass(frozen=True)
class _DurableState:
    submission: tuple
    snapshots: tuple[tuple, ...]
    cases: tuple[tuple, ...]
    events: tuple[tuple, ...]
    notifications: tuple[tuple, ...]
    jobs: tuple[tuple, ...]


@dataclass(frozen=True)
class _ApiState:
    author_detail: dict
    admin_detail: dict
    timeline: list[dict]
    admin_timeline: list[dict]
    workspace: dict
    notifications: list[dict]


async def _durable_state(
    system: RealSqliteMarket,
    fixture: _Fixture,
) -> _DurableState:
    async with system.sessions() as database:
        author_id = await database.scalar(
            select(User.id).where(User.auth_user_id == AUTHOR_AUTH_USER_ID)
        )
        submission = await database.get(PluginSubmission, fixture.submission_id)
        snapshots = (
            await database.execute(
                select(PluginSubmissionSnapshot)
                .where(PluginSubmissionSnapshot.submission_id == fixture.submission_id)
                .order_by(PluginSubmissionSnapshot.revision_number)
            )
        ).scalars().all()
        cases = (
            await database.execute(
                select(PluginReviewCase)
                .where(PluginReviewCase.submission_id == fixture.submission_id)
                .order_by(PluginReviewCase.id)
            )
        ).scalars().all()
        events = (
            await database.execute(
                select(PluginReviewEvent)
                .where(PluginReviewEvent.submission_id == fixture.submission_id)
                .order_by(PluginReviewEvent.id)
            )
        ).scalars().all()
        notifications = (
            await database.execute(
                select(Notification)
                .where(
                    Notification.user_id == author_id,
                    Notification.dedupe_key.like(
                        f"review:{fixture.submission_id}:%"
                    ),
                )
                .order_by(Notification.id)
            )
        ).scalars().all()
        jobs = (
            await database.execute(
                select(ReviewJob)
                .join(PluginSubmissionSnapshot)
                .where(PluginSubmissionSnapshot.submission_id == fixture.submission_id)
                .order_by(ReviewJob.id)
            )
        ).scalars().all()

    assert author_id is not None
    assert submission is not None
    return _DurableState(
        submission=(
            submission.status.value,
            submission.current_snapshot_id,
            submission.current_review_case_id,
        ),
        snapshots=tuple(
            (item.id, item.revision_number, item.description) for item in snapshots
        ),
        cases=tuple(
            (
                item.id,
                item.snapshot_id,
                item.status.value,
                item.decision.value if item.decision else None,
            )
            for item in cases
        ),
        events=tuple(
            (
                item.id,
                item.submission_id,
                item.case_id,
                item.actor_id,
                item.event_type.value,
                item.payload,
            )
            for item in events
        ),
        notifications=tuple(
            (
                item.id,
                item.user_id,
                item.type,
                item.title,
                item.content,
                item.target_url,
                item.dedupe_key,
                item.is_read,
                item.read_at,
                item.dismissed_at,
            )
            for item in notifications
        ),
        jobs=tuple((item.id, item.snapshot_id, item.status.value) for item in jobs),
    )


async def _api_state(system: RealSqliteMarket, fixture: _Fixture) -> _ApiState:
    requests = await asyncio.gather(
        system.client.get(
            f"/api/v1/review/submissions/{fixture.submission_id}",
            headers=fixture.author_headers,
        ),
        system.client.get(
            f"/api/v1/admin/review/submissions/{fixture.submission_id}",
            headers=fixture.reviewer_headers,
        ),
        system.client.get(
            f"/api/v1/review/submissions/{fixture.submission_id}/timeline",
            headers=fixture.author_headers,
        ),
        system.client.get(
            f"/api/v1/admin/review/submissions/{fixture.submission_id}/timeline",
            headers=fixture.reviewer_headers,
        ),
        system.client.get(
            f"/api/v1/review/submissions/{fixture.submission_id}/workspace",
            headers=fixture.author_headers,
        ),
        system.client.get(
            "/api/v1/notifications",
            headers=fixture.author_headers,
        ),
    )
    assert all(response.status_code == 200 for response in requests), [
        (response.status_code, response.text) for response in requests
    ]
    payloads = [response.json() for response in requests]
    notifications = [
        item
        for item in payloads[5]
        if f"submission={fixture.submission_id}" in (item["target_url"] or "")
    ]
    return _ApiState(
        author_detail=payloads[0],
        admin_detail=payloads[1],
        timeline=payloads[2],
        admin_timeline=payloads[3],
        workspace=payloads[4],
        notifications=notifications,
    )


def _assert_api_matches_database(api: _ApiState, state: _DurableState) -> None:
    status, current_snapshot_id, current_case_id = state.submission
    for detail in (api.author_detail, api.admin_detail):
        assert detail["status"] == status
        assert detail["current_snapshot_id"] == current_snapshot_id
        assert detail["current_review_case_id"] == current_case_id
        assert detail["current_snapshot"]["id"] == current_snapshot_id
        assert [(item["id"], item["revision_number"]) for item in detail["snapshots"]] == [
            (item[0], item[1]) for item in state.snapshots
        ]
        assert [
            (
                item["id"],
                item["submission_id"],
                item["case_id"],
                item["actor_id"],
                item["event_type"],
                item["payload"],
            )
            for item in detail["events"]
        ] == list(state.events)
        assert [
            (
                item["id"],
                item["snapshot_id"],
                item["status"],
                item["decision"],
            )
            for item in detail["review_cases"]
        ] == list(state.cases)
        if current_case_id is None:
            assert detail["current_review_case"] is None
        else:
            current = detail["current_review_case"]
            durable = next(item for item in state.cases if item[0] == current_case_id)
            assert (
                current["id"],
                current["snapshot_id"],
                current["status"],
                current["decision"],
            ) == durable

    assert api.workspace["submission"]["status"] == status
    assert api.workspace["submission"]["current_snapshot_id"] == current_snapshot_id
    assert api.workspace["submission"]["current_review_case_id"] == current_case_id

    projected_kind = {
        ReviewEventType.DRAFT_UPDATED.value: "revision_created",
    }
    durable_event_pairs = [
        (projected_kind.get(item[4], item[4]), item[0]) for item in state.events
    ]
    review_event_names = {
        projected_kind.get(item.value, item.value) for item in ReviewEventType
    }
    for timeline in (api.timeline, api.admin_timeline):
        projected = [
            (item["kind"], item["source_id"])
            for item in timeline
            if item["kind"] in review_event_names
        ]
        assert len(projected) == len(state.events)
        assert projected == durable_event_pairs
    workspace_projected = [
        (item["kind"], item["source_id"])
        for group in api.workspace["activity"]["groups"]
        for item in group["items"]
        if item["kind"] in review_event_names
    ]
    assert api.workspace["activity"]["raw_count"] == len(state.events)
    assert api.workspace["activity"]["total_raw_count"] == len(state.events)
    assert len(workspace_projected) == len(state.events)
    assert workspace_projected == list(reversed(durable_event_pairs))

    assert [
        (
            item["id"],
            item["user_id"],
            item["type"],
            item["title"],
            item["content"],
            item["target_url"],
            item["is_read"],
            item["read_at"],
            item["dismissed_at"],
        )
        for item in api.notifications
    ] == [
        (
            item[0],
            item[1],
            item[2],
            item[3],
            item[4],
            item[5],
            item[7],
            item[8],
            item[9],
        )
        for item in state.notifications
    ]


def _is_exact_issue_72(state: _DurableState) -> bool:
    if len(state.snapshots) != 2 or len(state.cases) != 1:
        return False
    revision_one_id, revision_two_id = (item[0] for item in state.snapshots)
    review_case = state.cases[0]
    started_events = [
        item for item in state.events if item[4] == ReviewEventType.REVIEW_STARTED.value
    ]
    return (
        state.submission == ("in_review", revision_two_id, review_case[0])
        and review_case[1:] == (revision_one_id, "open", None)
        and len(started_events) == 1
        and started_events[0][2] == review_case[0]
        and started_events[0][5].get("snapshot_id") == revision_one_id
        and len(state.notifications) == 1
        and state.jobs == ()
    )


def _assert_review_started_notification(
    state: _DurableState,
    *,
    submission_id: int,
    case_id: int,
) -> int:
    assert len(state.notifications) == 1
    notification = state.notifications[0]
    author_id = notification[1]
    assert notification[2:] == (
        "review_handoff",
        "插件申请已开始审核",
        "审核员已接手你的插件申请，可在申请详情中查看进度。",
        f"/my/plugins?submission={submission_id}&section=overview",
        f"review:{submission_id}:case:{case_id}:started",
        False,
        None,
        None,
    )
    return author_id


def _assert_exact_issue_72(
    *,
    state: _DurableState,
    api: _ApiState,
    fixture: _Fixture,
    initial_revision,
    initial_start,
) -> None:
    revision_one_id, revision_two_id = _assert_common_converged(state)
    review_case = state.cases[0]
    case_id = review_case[0]
    assert state.submission == ("in_review", revision_two_id, case_id)
    assert review_case[1:] == (revision_one_id, "open", None)

    author_id = _assert_review_started_notification(
        state,
        submission_id=fixture.submission_id,
        case_id=case_id,
    )
    draft_event, submitted_event, revision_event, start_event = state.events
    reviewer_id = start_event[3]
    assert reviewer_id is not None and reviewer_id != author_id
    assert state.events == (
        (
            draft_event[0],
            fixture.submission_id,
            None,
            author_id,
            "draft_created",
            {"snapshot_id": revision_one_id},
        ),
        (
            submitted_event[0],
            fixture.submission_id,
            None,
            author_id,
            "submitted",
            {
                "note": "Ready for the revision/start serialization check.",
                "snapshot_id": revision_one_id,
                "review_job_id": None,
            },
        ),
        (
            revision_event[0],
            fixture.submission_id,
            None,
            author_id,
            "draft_updated",
            {
                "note": fixture.revision_body["note"],
                "snapshot_id": revision_two_id,
                "revision_number": 2,
                "previous_case_id": None,
                "review_job_id": None,
            },
        ),
        (
            start_event[0],
            fixture.submission_id,
            case_id,
            reviewer_id,
            "review_started",
            {
                "note": "Start review while the author publishes Revision 2.",
                "snapshot_id": revision_one_id,
            },
        ),
    )
    assert len({item[0] for item in state.events}) == 4
    assert state.jobs == ()

    _assert_response(
        initial_revision,
        status="in_review",
        snapshot_id=revision_two_id,
        case_id=case_id,
        case_snapshot_id=revision_one_id,
    )
    _assert_response(
        initial_start,
        status="in_review",
        snapshot_id=revision_two_id,
        case_id=case_id,
        case_snapshot_id=revision_one_id,
    )
    assert initial_revision.json() == api.author_detail
    start_payload = initial_start.json()
    assert start_payload == {
        key: api.admin_detail[key]
        for key in start_payload
    }


def _assert_common_converged(state: _DurableState) -> tuple[int, int]:
    assert len(state.snapshots) == 2
    assert [item[1] for item in state.snapshots] == [1, 2]
    revision_one_id, revision_two_id = (item[0] for item in state.snapshots)
    assert state.submission[1] == revision_two_id
    assert len(state.cases) == 1
    assert [item[4] for item in state.events] == [
        ReviewEventType.DRAFT_CREATED.value,
        ReviewEventType.SUBMITTED.value,
        ReviewEventType.REVIEW_STARTED.value,
        ReviewEventType.DRAFT_UPDATED.value,
    ] or [item[4] for item in state.events] == [
        ReviewEventType.DRAFT_CREATED.value,
        ReviewEventType.SUBMITTED.value,
        ReviewEventType.DRAFT_UPDATED.value,
        ReviewEventType.REVIEW_STARTED.value,
    ]
    assert len({item[0] for item in state.events}) == 4
    assert len(state.notifications) == 1
    assert state.notifications[0][2:4] == (
        "review_handoff",
        "插件申请已开始审核",
    )
    assert state.jobs == ()
    return revision_one_id, revision_two_id


def _assert_revision_then_start(
    state: _DurableState,
    *,
    submission_id: int,
) -> None:
    _, revision_two_id = _assert_common_converged(state)
    review_case = state.cases[0]
    assert state.submission == ("in_review", revision_two_id, review_case[0])
    assert review_case[1:] == (revision_two_id, "open", None)
    assert [item[4] for item in state.events] == [
        "draft_created",
        "submitted",
        "draft_updated",
        "review_started",
    ]
    revision_event, start_event = state.events[2:]
    assert revision_event[2] is None
    assert revision_event[5]["snapshot_id"] == revision_two_id
    assert revision_event[5]["revision_number"] == 2
    assert revision_event[5]["previous_case_id"] is None
    assert revision_event[5]["review_job_id"] is None
    assert start_event[2] == review_case[0]
    assert start_event[5]["snapshot_id"] == revision_two_id
    _assert_review_started_notification(
        state,
        submission_id=submission_id,
        case_id=review_case[0],
    )


def _assert_start_then_revision(
    state: _DurableState,
    *,
    submission_id: int,
) -> None:
    revision_one_id, revision_two_id = _assert_common_converged(state)
    review_case = state.cases[0]
    assert state.submission == ("submitted", revision_two_id, None)
    assert review_case[1:] == (
        revision_one_id,
        ReviewCaseStatus.CLOSED.value,
        ReviewDecision.SUPERSEDED.value,
    )
    assert [item[4] for item in state.events] == [
        "draft_created",
        "submitted",
        "review_started",
        "draft_updated",
    ]
    start_event, revision_event = state.events[2:]
    assert start_event[2] == review_case[0]
    assert start_event[5]["snapshot_id"] == revision_one_id
    assert revision_event[2] == review_case[0]
    assert revision_event[5]["snapshot_id"] == revision_two_id
    assert revision_event[5]["revision_number"] == 2
    assert revision_event[5]["previous_case_id"] == review_case[0]
    assert revision_event[5]["review_job_id"] is None
    _assert_review_started_notification(
        state,
        submission_id=submission_id,
        case_id=review_case[0],
    )


def _assert_response(
    response,
    *,
    status: str,
    snapshot_id: int,
    case_id: int | None,
    case_snapshot_id: int | None,
) -> None:
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == status
    assert payload["current_snapshot_id"] == snapshot_id
    assert payload["current_review_case_id"] == case_id
    if case_id is None:
        assert payload["current_review_case"] is None
    else:
        assert payload["current_review_case"]["id"] == case_id
        assert payload["current_review_case"]["snapshot_id"] == case_snapshot_id


@pytest.mark.parametrize("order", ["revision_then_start", "start_then_revision"])
async def test_sequential_controls_are_serializable(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
    order: str,
):
    system = real_sqlite_market
    _install_external_auth(monkeypatch)
    fixture = await _create_submitted(system, slug=f"revision_start_{order}")

    if order == "revision_then_start":
        revision = await _revise(system, fixture)
        start = await _start(system, fixture)
        assert revision.status_code == start.status_code == 200
        revision_two_id = revision.json()["current_snapshot_id"]
        case_id = start.json()["current_review_case_id"]
        _assert_response(
            revision,
            status="submitted",
            snapshot_id=revision_two_id,
            case_id=None,
            case_snapshot_id=None,
        )
        _assert_response(
            start,
            status="in_review",
            snapshot_id=revision_two_id,
            case_id=case_id,
            case_snapshot_id=revision_two_id,
        )
    else:
        start = await _start(system, fixture)
        revision = await _revise(system, fixture)
        assert start.status_code == revision.status_code == 200
        case_id = start.json()["current_review_case_id"]
        revision_two_id = revision.json()["current_snapshot_id"]
        _assert_response(
            start,
            status="in_review",
            snapshot_id=fixture.revision_one_id,
            case_id=case_id,
            case_snapshot_id=fixture.revision_one_id,
        )
        _assert_response(
            revision,
            status="submitted",
            snapshot_id=revision_two_id,
            case_id=None,
            case_snapshot_id=None,
        )

    await system.engine.dispose()
    state = await _durable_state(system, fixture)
    api = await _api_state(system, fixture)
    _assert_api_matches_database(api, state)
    if order == "revision_then_start":
        _assert_revision_then_start(state, submission_id=fixture.submission_id)
    else:
        _assert_start_then_revision(state, submission_id=fixture.submission_id)
    await assert_real_sqlite_is_healthy(system)


async def test_approval_rejects_a_historical_case_snapshot_mismatch(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
):
    """A legacy torn case cannot approve a newer unreviewed snapshot."""
    system = real_sqlite_market
    _install_external_auth(monkeypatch)
    fixture = await _create_submitted(system, slug="historical_case_snapshot_mismatch")

    started = await _start(system, fixture)
    assert started.status_code == 200, started.text
    case_id = started.json()["current_review_case_id"]
    revised = await _revise(system, fixture)
    assert revised.status_code == 200, revised.text
    revision_two_id = revised.json()["current_snapshot_id"]

    # Fixture setup reconstructs the durable shape produced by the historical
    # race. The behavior under test still enters through the public HTTP API.
    async with system.sessions() as database:
        submission = await database.get(PluginSubmission, fixture.submission_id)
        review_case = await database.get(PluginReviewCase, case_id)
        assert submission is not None and review_case is not None
        submission.status = SubmissionStatus.IN_REVIEW
        submission.current_review_case_id = case_id
        review_case.status = ReviewCaseStatus.OPEN
        review_case.decision = None
        review_case.closed_by = None
        review_case.closed_at = None
        review_case.decision_summary = None
        await database.commit()

    approval = await system.client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers=fixture.reviewer_headers,
        json={"summary": "Must not approve Rev2 with Rev1 review evidence."},
    )
    assert approval.status_code == 409, approval.text
    assert "快照或审核案件已变化" in approval.json()["detail"]

    async with system.sessions() as database:
        plugins = (await database.execute(select(Plugin))).scalars().all()
        approved_events = (
            await database.execute(
                select(PluginReviewEvent).where(
                    PluginReviewEvent.submission_id == fixture.submission_id,
                    PluginReviewEvent.event_type == ReviewEventType.APPROVED,
                )
            )
        ).scalars().all()
    assert plugins == []
    assert approved_events == []

    detail = await system.client.get(
        f"/api/v1/admin/review/submissions/{fixture.submission_id}",
        headers=fixture.reviewer_headers,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["current_snapshot_id"] == revision_two_id
    assert detail.json()["current_review_case"]["snapshot_id"] == fixture.revision_one_id
    await assert_real_sqlite_is_healthy(system)


async def test_revision_crossed_with_start_converges_to_a_sequential_control(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
):
    system = real_sqlite_market
    gate = _install_external_auth(monkeypatch)
    # Try at most 16 independent submissions, stopping as soon as the exact
    # known torn state is fully audited. Legal schedules are audited and the
    # loop continues; any third state fails immediately.
    for attempt in range(16):
        fixture = await _create_submitted(
            system,
            slug=f"revision_start_concurrent_{attempt}",
        )

        gate.arm()
        revision_task = asyncio.create_task(_revise(system, fixture))
        start_task = asyncio.create_task(_start(system, fixture))
        tasks = (revision_task, start_task)
        try:
            revision, start = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        assert gate.released_arrivals == frozenset({AUTHOR_TOKEN, REVIEWER_TOKEN})
        assert sorted(gate.arrivals) == sorted([AUTHOR_TOKEN, REVIEWER_TOKEN])
        evidence = {
            "attempt": attempt,
            "revision": (revision.status_code, revision.text),
            "start": (start.status_code, start.text),
        }
        assert revision.status_code < 500, evidence
        assert start.status_code < 500, evidence
        initial_revision = revision
        initial_start = start
        revision_lost = revision.status_code != 200
        start_lost = start.status_code != 200
        assert not (revision_lost and start_lost), evidence

        if revision_lost:
            assert revision.status_code == 409, evidence
            revision = await _revise(system, fixture)
            assert revision.status_code == 200, revision.text
        elif start_lost:
            assert start.status_code == 409, evidence
            start = await _start(system, fixture)
            assert start.status_code == 200, start.text

        await system.engine.dispose()
        state = await _durable_state(system, fixture)
        api = await _api_state(system, fixture)
        _assert_api_matches_database(api, state)

        exact_issue_72_shape = (
            initial_revision.status_code == initial_start.status_code == 200
            and _is_exact_issue_72(state)
        )
        if exact_issue_72_shape:
            _assert_exact_issue_72(
                state=state,
                api=api,
                fixture=fixture,
                initial_revision=initial_revision,
                initial_start=initial_start,
            )
        exact_issue_72 = exact_issue_72_shape
        if not exact_issue_72:
            try:
                _assert_revision_then_start(
                    state,
                    submission_id=fixture.submission_id,
                )
                legal_order = "revision_then_start"
            except AssertionError:
                _assert_start_then_revision(
                    state,
                    submission_id=fixture.submission_id,
                )
                legal_order = "start_then_revision"

            revision_two_id = state.snapshots[1][0]
            case_id = state.cases[0][0]
            if legal_order == "revision_then_start":
                assert initial_revision.status_code == 200, evidence
                _assert_response(
                    initial_revision,
                    status="submitted",
                    snapshot_id=revision_two_id,
                    case_id=None,
                    case_snapshot_id=None,
                )
                if initial_start.status_code == 200:
                    _assert_response(
                        initial_start,
                        status="in_review",
                        snapshot_id=revision_two_id,
                        case_id=case_id,
                        case_snapshot_id=revision_two_id,
                    )
            else:
                assert initial_start.status_code == 200, evidence
                _assert_response(
                    initial_start,
                    status="in_review",
                    snapshot_id=fixture.revision_one_id,
                    case_id=case_id,
                    case_snapshot_id=fixture.revision_one_id,
                )
                if initial_revision.status_code == 200:
                    _assert_response(
                        initial_revision,
                        status="submitted",
                        snapshot_id=revision_two_id,
                        case_id=None,
                        case_snapshot_id=None,
                    )

        # Freeze the complete public and durable evidence before retrying.
        frozen_state = state
        frozen_api = api
        if revision_lost:
            stable_retry = await _revise(system, fixture)
            assert stable_retry.status_code == 409, stable_retry.text
        elif start_lost:
            stable_retry = await _start(system, fixture)
            assert stable_retry.status_code == 200, stable_retry.text
            assert stable_retry.json()["current_review_case_id"] == state.cases[0][0]
        elif exact_issue_72:
            stale_revision = await _revise(system, fixture)
            idempotent_start = await _start(system, fixture)
            assert stale_revision.status_code == 409, stale_revision.text
            assert idempotent_start.status_code == 200, idempotent_start.text
            assert idempotent_start.json()["current_review_case_id"] == state.cases[0][0]

        await system.engine.dispose()
        state_after_retry = await _durable_state(system, fixture)
        api_after_retry = await _api_state(system, fixture)
        assert state_after_retry == frozen_state
        assert api_after_retry == frozen_api
        _assert_api_matches_database(api_after_retry, state_after_retry)
        await assert_real_sqlite_is_healthy(system)

        if exact_issue_72:
            raise RevisionStartSnapshotTorn(
                "both public HTTP operations returned 200 but current_snapshot is "
                "Rev2 while the sole open current case and review_started event "
                "remain bound to Rev1"
            )
