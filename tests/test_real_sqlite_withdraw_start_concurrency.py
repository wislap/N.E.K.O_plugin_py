from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core import security as security_module
from app.models import (
    Notification,
    PluginReviewCase,
    PluginReviewEvent,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewEventType,
    ReviewJob,
    User,
)
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    real_sqlite_market,  # noqa: F401
)

pytestmark = pytest.mark.asyncio

AUTHOR_TOKEN = "withdraw-start-author-token"
REVIEWER_TOKEN = "withdraw-start-reviewer-token"
AUTHOR_AUTH_USER_ID = "auth-withdraw-start-author"
REVIEWER_AUTH_USER_ID = "auth-withdraw-start-reviewer"

CLOSED_PROGRESS = {
    "phase": "closed",
    "next_actor": "none",
    "title": "审核已结束",
    "description": "该申请已形成审核结论。",
    "diagnostic_code": None,
    "automated_check": {
        "execution_state": "idle",
        "conclusion": None,
        "finding_count": 0,
    },
}
HUMAN_REVIEW_PROGRESS = {
    "phase": "human_review",
    "next_actor": "reviewer",
    "title": "人工审核中",
    "description": "审核员正在检查当前快照和处理审核意见。",
    "diagnostic_code": None,
    "automated_check": {
        "execution_state": "idle",
        "conclusion": None,
        "finding_count": 0,
    },
}


class WithdrawStartTorn(AssertionError):
    """GitHub #73's exact canceled/in-review state with an open case."""


def _utc_iso(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    parsed = (
        datetime.fromisoformat(value)
        if isinstance(value, str)
        else value
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _utc_datetime(value: datetime | str) -> datetime:
    normalized = _utc_iso(value)
    assert normalized is not None
    return datetime.fromisoformat(normalized)


class _ExternalAuthArrivalGate:
    """The only race seam: synchronize the two public requests at Auth."""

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
        AUTHOR_TOKEN: _claims(AUTHOR_AUTH_USER_ID, "withdraw-start-author"),
        REVIEWER_TOKEN: _claims(REVIEWER_AUTH_USER_ID, "withdraw-start-reviewer"),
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
    snapshot_id: int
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
            "plugin_name": "Withdraw Start Race",
            "plugin_slug": slug,
            "description": "Withdrawal must serialize with starting review.",
            "submitted_ref": "main",
            "resolved_commit": "8" * 40,
        },
    )
    assert draft.status_code == 201, draft.text
    submission_id = draft.json()["id"]
    submitted = await system.client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=author_headers,
        json={"note": "Ready for withdrawal/start serialization."},
    )
    assert submitted.status_code == 200, submitted.text
    return _Fixture(
        submission_id=submission_id,
        snapshot_id=submitted.json()["current_snapshot_id"],
        author_headers=author_headers,
        reviewer_headers=reviewer_headers,
    )


async def _withdraw(system: RealSqliteMarket, fixture: _Fixture):
    return await system.client.post(
        f"/api/v1/review/submissions/{fixture.submission_id}/withdraw",
        headers=fixture.author_headers,
        json={"note": "Author withdraws this submission."},
    )


async def _start(system: RealSqliteMarket, fixture: _Fixture):
    return await system.client.post(
        f"/api/v1/admin/review/submissions/{fixture.submission_id}/start",
        headers=fixture.reviewer_headers,
        json={"note": "Reviewer starts this submission."},
    )


@dataclass(frozen=True)
class _DurableState:
    author_id: int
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
        author_id=author_id,
        submission=(
            submission.id,
            submission.author_id,
            submission.status.value,
            submission.decision.value if submission.decision else None,
            submission.plugin_id,
            submission.current_snapshot_id,
            submission.current_review_case_id,
            _utc_iso(submission.created_at),
            _utc_iso(submission.updated_at),
            _utc_iso(submission.submitted_at),
            _utc_iso(submission.closed_at),
        ),
        snapshots=tuple(
            (item.id, item.revision_number, item.resolved_commit) for item in snapshots
        ),
        cases=tuple(
            (
                item.id,
                item.submission_id,
                item.snapshot_id,
                item.status.value,
                item.decision.value if item.decision else None,
                item.opened_by,
                item.closed_by,
                item.decision_summary,
                _utc_iso(item.opened_at),
                _utc_iso(item.closed_at),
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
                _utc_iso(item.created_at),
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
                item.dedupe_key,
                item.target_url,
                item.is_read,
                _utc_iso(item.created_at),
                _utc_iso(item.read_at),
                _utc_iso(item.dismissed_at),
            )
            for item in notifications
        ),
        jobs=tuple((item.id, item.snapshot_id, item.status.value) for item in jobs),
    )


async def _api_state(system: RealSqliteMarket, fixture: _Fixture) -> _ApiState:
    responses = await asyncio.gather(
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
    assert all(response.status_code == 200 for response in responses), [
        (response.status_code, response.text) for response in responses
    ]
    payloads = [response.json() for response in responses]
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
    (
        _submission_id,
        _author_id,
        status,
        decision,
        plugin_id,
        snapshot_id,
        case_id,
        _created_at,
        _updated_at,
        _submitted_at,
        _closed_at,
    ) = state.submission
    for detail in (api.author_detail, api.admin_detail):
        assert (
            detail["id"],
            detail["author_id"],
            detail["status"],
            detail["decision"],
            detail["plugin_id"],
            detail["current_snapshot_id"],
            detail["current_review_case_id"],
            _utc_iso(detail["created_at"]),
            _utc_iso(detail["updated_at"]),
            _utc_iso(detail["submitted_at"]),
            _utc_iso(detail["closed_at"]),
        ) == state.submission
        assert detail["current_snapshot"]["id"] == snapshot_id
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
                _utc_iso(item["created_at"]),
            )
            for item in detail["events"]
        ] == list(state.events)
        assert [
            (
                item["id"],
                item["submission_id"],
                item["snapshot_id"],
                item["status"],
                item["decision"],
                item["opened_by"],
                item["closed_by"],
                item["decision_summary"],
                _utc_iso(item["opened_at"]),
                _utc_iso(item["closed_at"]),
            )
            for item in detail["review_cases"]
        ] == list(state.cases)
        if case_id is None:
            assert detail["current_review_case"] is None
        else:
            durable_case = next(item for item in state.cases if item[0] == case_id)
            current_case = detail["current_review_case"]
            assert (
                current_case["id"],
                current_case["submission_id"],
                current_case["snapshot_id"],
                current_case["status"],
                current_case["decision"],
                current_case["opened_by"],
                current_case["closed_by"],
                current_case["decision_summary"],
                _utc_iso(current_case["opened_at"]),
                _utc_iso(current_case["closed_at"]),
            ) == durable_case
            assert current_case["comments"] == []
        assert detail["review_progress"] == (
            CLOSED_PROGRESS if status == "closed" else HUMAN_REVIEW_PROGRESS
        )

    assert api.workspace["submission"]["status"] == status
    assert api.workspace["submission"]["decision"] == decision
    assert api.workspace["submission"]["plugin_id"] == plugin_id
    assert api.workspace["submission"]["current_snapshot_id"] == snapshot_id
    assert api.workspace["submission"]["current_review_case_id"] == case_id
    assert api.workspace["submission"]["review_progress"] == (
        CLOSED_PROGRESS if status == "closed" else HUMAN_REVIEW_PROGRESS
    )
    if status == "closed":
        assert api.workspace["submission"]["review_progress"]["phase"] == "closed"
        assert api.workspace["overview"]["next_actor"] == "none"
        assert api.workspace["overview"]["action_count"] == 0

    event_names = {event.value for event in ReviewEventType}
    expected_timeline = [
        (
            item[0],
            item[4],
            item[1],
            item[2],
            item[3],
            item[6],
            item[5],
        )
        for item in state.events
    ]
    for timeline in (api.timeline, api.admin_timeline):
        projected = {
            item["source_id"]
            for item in timeline
            if item["kind"] in event_names
        }
        assert len(timeline) == len(state.events)
        assert len(projected) == len(state.events)
        assert [
            (
                item["source_id"],
                item["kind"],
                item["submission_id"],
                item["case_id"],
                item["actor_id"],
                _utc_iso(item["occurred_at"]),
                item["metadata"],
            )
            for item in timeline
        ] == expected_timeline

    activity = api.workspace["activity"]
    assert activity["raw_count"] == len(state.events)
    assert activity["total_raw_count"] == len(state.events)
    assert activity["has_more"] is False
    assert activity["next_cursor"] is None
    assert len(activity["groups"]) == len(state.events)
    assert all(group["raw_count"] == 1 for group in activity["groups"])
    assert all(len(group["items"]) == 1 for group in activity["groups"])
    workspace_items = [
        item
        for group in api.workspace["activity"]["groups"]
        for item in group["items"]
    ]
    assert [(item["source_id"], item["kind"]) for item in workspace_items] == [
        (item[0], item[4]) for item in reversed(state.events)
    ]
    assert len({item["source_id"] for item in workspace_items}) == len(state.events)
    timeline_by_source = {item["source_id"]: item for item in api.timeline}
    shared_item_fields = (
        "id",
        "kind",
        "actor_role",
        "actor_id",
        "next_actor",
        "submission_id",
        "snapshot_id",
        "case_id",
        "check_id",
        "source_id",
        "outcome",
        "finding_count",
        "detail",
    )
    for group, workspace_item in zip(activity["groups"], workspace_items, strict=True):
        timeline_item = timeline_by_source[workspace_item["source_id"]]
        assert {field: workspace_item[field] for field in shared_item_fields} == {
            field: timeline_item[field] for field in shared_item_fields
        }
        assert _utc_iso(workspace_item["occurred_at"]) == _utc_iso(
            timeline_item["occurred_at"]
        )
        expected_workspace_metadata = dict(timeline_item["metadata"])
        if timeline_item["snapshot_id"] == state.snapshots[0][0]:
            expected_workspace_metadata.update(
                revision_number=1,
                commit_sha="8" * 40,
                submitted_ref="main",
            )
        assert workspace_item["metadata"] == expected_workspace_metadata
        assert group["id"] == workspace_item["id"]
        assert group["kind"] == workspace_item["kind"]
        assert group["importance"] == "important"
        assert group["actor_role"] == workspace_item["actor_role"]
        assert _utc_iso(group["started_at"]) == _utc_iso(workspace_item["occurred_at"])
        assert _utc_iso(group["ended_at"]) == _utc_iso(workspace_item["occurred_at"])

    assert [
        (
            item["id"],
            item["user_id"],
            item["type"],
            item["title"],
            item["content"],
            item["target_url"],
            item["is_read"],
            _utc_iso(item["created_at"]),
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
            item[6],
            item[7],
            item[8],
            item[9],
            item[10],
        )
        for item in state.notifications
    ]


def _assert_withdraw_then_start(
    state: _DurableState,
    *,
    fixture: _Fixture,
) -> None:
    assert state.submission[:7] == (
        fixture.submission_id,
        state.author_id,
        "closed",
        "canceled",
        None,
        fixture.snapshot_id,
        None,
    )
    assert all(state.submission[index] is not None for index in (7, 8, 9, 10))
    assert state.snapshots == ((fixture.snapshot_id, 1, "8" * 40),)
    assert state.cases == ()
    assert [item[1:6] for item in state.events] == [
        (
            fixture.submission_id,
            None,
            state.author_id,
            "draft_created",
            {"snapshot_id": fixture.snapshot_id},
        ),
        (
            fixture.submission_id,
            None,
            state.author_id,
            "submitted",
            {
                "note": "Ready for withdrawal/start serialization.",
                "snapshot_id": fixture.snapshot_id,
                "review_job_id": None,
            },
        ),
        (
            fixture.submission_id,
            None,
            state.author_id,
            "withdrawn",
            {"note": "Author withdraws this submission."},
        ),
    ]
    assert all(item[6] is not None for item in state.events)
    assert state.notifications == ()
    assert state.jobs == ()


def _assert_start_then_withdraw(
    state: _DurableState,
    *,
    fixture: _Fixture,
) -> None:
    assert len(state.cases) == 1
    case_id = state.cases[0][0]
    review_case = state.cases[0]
    reviewer_id = review_case[5]
    assert reviewer_id is not None and reviewer_id != state.author_id
    assert state.submission[:7] == (
        fixture.submission_id,
        state.author_id,
        "closed",
        "canceled",
        None,
        fixture.snapshot_id,
        case_id,
    )
    assert all(state.submission[index] is not None for index in (7, 8, 9, 10))
    assert state.snapshots == ((fixture.snapshot_id, 1, "8" * 40),)
    assert review_case[:8] == (
        case_id,
        fixture.submission_id,
        fixture.snapshot_id,
        "closed",
        "canceled",
        reviewer_id,
        state.author_id,
        "Author withdraws this submission.",
    )
    assert review_case[8] is not None and review_case[9] is not None
    assert [item[4] for item in state.events] == [
        "draft_created",
        "submitted",
        "review_started",
        "withdrawn",
    ]
    start_event, withdraw_event = state.events[2:]
    assert start_event[1] == withdraw_event[1] == fixture.submission_id
    assert start_event[2] == withdraw_event[2] == case_id
    assert start_event[3] == reviewer_id
    assert withdraw_event[3] == state.author_id
    assert start_event[5] == {
        "note": "Reviewer starts this submission.",
        "snapshot_id": fixture.snapshot_id,
    }
    assert withdraw_event[5] == {"note": "Author withdraws this submission."}
    assert start_event[6] is not None and withdraw_event[6] is not None
    assert len(state.notifications) == 1
    assert state.notifications[0][2:6] == (
        "review_handoff",
        "插件申请已开始审核",
        "审核员已接手你的插件申请，可在申请详情中查看进度。",
        f"review:{fixture.submission_id}:case:{case_id}:started",
    )
    assert state.notifications[0][1] == state.author_id
    assert state.notifications[0][6:] == (
        f"/my/plugins?submission={fixture.submission_id}&section=overview",
        False,
        state.notifications[0][8],
        None,
        None,
    )
    assert state.notifications[0][8] is not None
    assert state.jobs == ()


def _assert_start_only(
    state: _DurableState,
    *,
    fixture: _Fixture,
) -> None:
    assert len(state.cases) == 1
    review_case = state.cases[0]
    case_id = review_case[0]
    reviewer_id = review_case[5]
    assert reviewer_id is not None and reviewer_id != state.author_id
    assert state.submission[:7] == (
        fixture.submission_id,
        state.author_id,
        "in_review",
        None,
        None,
        fixture.snapshot_id,
        case_id,
    )
    assert state.submission[10] is None
    assert state.snapshots == ((fixture.snapshot_id, 1, "8" * 40),)
    assert review_case[:8] == (
        case_id,
        fixture.submission_id,
        fixture.snapshot_id,
        "open",
        None,
        reviewer_id,
        None,
        None,
    )
    assert review_case[8] is not None and review_case[9] is None
    assert [item[4] for item in state.events] == [
        "draft_created",
        "submitted",
        "review_started",
    ]
    assert len(state.notifications) == 1
    assert state.notifications[0][1:8] == (
        state.author_id,
        "review_handoff",
        "插件申请已开始审核",
        "审核员已接手你的插件申请，可在申请详情中查看进度。",
        f"review:{fixture.submission_id}:case:{case_id}:started",
        f"/my/plugins?submission={fixture.submission_id}&section=overview",
        False,
    )
    assert state.jobs == ()


@pytest.mark.parametrize("order", ["withdraw_then_start", "start_then_withdraw"])
async def test_sequential_controls_are_serializable(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
    order: str,
):
    system = real_sqlite_market
    _install_external_auth(monkeypatch)
    fixture = await _create_submitted(system, slug=f"withdraw_start_{order}")

    if order == "withdraw_then_start":
        withdraw = await _withdraw(system, fixture)
        start = await _start(system, fixture)
        assert withdraw.status_code == 200, withdraw.text
        assert withdraw.json()["status"] == "closed"
        assert withdraw.json()["decision"] == "canceled"
        assert withdraw.json()["current_review_case_id"] is None
        assert start.status_code == 409, start.text
        assert "已关闭的申请不能开始审核" in start.json()["detail"]
    else:
        start = await _start(system, fixture)
        withdraw = await _withdraw(system, fixture)
        assert start.status_code == 200, start.text
        case_id = start.json()["current_review_case_id"]
        assert start.json()["status"] == "in_review"
        assert start.json()["current_review_case"]["status"] == "open"
        assert withdraw.status_code == 200, withdraw.text
        assert withdraw.json()["status"] == "closed"
        assert withdraw.json()["decision"] == "canceled"
        assert withdraw.json()["current_review_case_id"] == case_id
        assert withdraw.json()["current_review_case"]["status"] == "closed"
        assert withdraw.json()["current_review_case"]["decision"] == "canceled"

    await system.engine.dispose()
    state = await _durable_state(system, fixture)
    api = await _api_state(system, fixture)
    _assert_api_matches_database(api, state)
    if order == "withdraw_then_start":
        _assert_withdraw_then_start(state, fixture=fixture)
    else:
        _assert_start_then_withdraw(state, fixture=fixture)
    await assert_real_sqlite_is_healthy(system)


def _assert_withdraw_response(response, *, fixture: _Fixture, case_id: int | None) -> None:
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["id"] == fixture.submission_id
    assert payload["status"] == "closed"
    assert payload["decision"] == "canceled"
    assert payload["plugin_id"] is None
    assert payload["current_snapshot_id"] == fixture.snapshot_id
    assert payload["current_review_case_id"] == case_id
    if case_id is None:
        assert payload["current_review_case"] is None
    else:
        assert payload["current_review_case"]["id"] == case_id
        assert payload["current_review_case"]["snapshot_id"] == fixture.snapshot_id
        assert payload["current_review_case"]["status"] == "closed"
        assert payload["current_review_case"]["decision"] == "canceled"


def _assert_start_response(response, *, fixture: _Fixture, case_id: int) -> None:
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["id"] == fixture.submission_id
    assert payload["status"] == "in_review"
    assert payload["decision"] is None
    assert payload["plugin_id"] is None
    assert payload["current_snapshot_id"] == fixture.snapshot_id
    assert payload["current_review_case_id"] == case_id
    assert payload["current_review_case"]["id"] == case_id
    assert payload["current_review_case"]["snapshot_id"] == fixture.snapshot_id
    assert payload["current_review_case"]["status"] == "open"
    assert payload["current_review_case"]["decision"] is None


def _has_response_identity(
    payload: dict,
    *,
    fixture: _Fixture,
    case_id: int | None,
) -> bool:
    if not (
        payload["id"] == fixture.submission_id
        and payload["plugin_id"] is None
        and payload["current_snapshot_id"] == fixture.snapshot_id
        and payload["current_snapshot"]["id"] == fixture.snapshot_id
        and payload["current_snapshot"]["submission_id"] == fixture.submission_id
        and payload["current_review_case_id"] == case_id
    ):
        return False
    if case_id is None:
        return payload["current_review_case"] is None
    current_case = payload["current_review_case"]
    return (
        current_case["id"] == case_id
        and current_case["submission_id"] == fixture.submission_id
        and current_case["snapshot_id"] == fixture.snapshot_id
    )


def _response_case_matches(payload: dict, durable_case: tuple) -> bool:
    current_case = payload["current_review_case"]
    return (
        current_case is not None
        and (
            current_case["id"],
            current_case["submission_id"],
            current_case["snapshot_id"],
            current_case["status"],
            current_case["decision"],
            current_case["opened_by"],
            current_case["closed_by"],
            current_case["decision_summary"],
            _utc_iso(current_case["opened_at"]),
            _utc_iso(current_case["closed_at"]),
        )
        == durable_case
        and current_case["comments"] == []
    )


def _response_static_fields_match(payload: dict, fresh_detail: dict) -> bool:
    return (
        payload["id"] == fresh_detail["id"]
        and payload["plugin_id"] == fresh_detail["plugin_id"]
        and payload["author_id"] == fresh_detail["author_id"]
        and payload["current_snapshot_id"] == fresh_detail["current_snapshot_id"]
        and _utc_iso(payload["created_at"]) == _utc_iso(fresh_detail["created_at"])
        and _utc_iso(payload["submitted_at"])
        == _utc_iso(fresh_detail["submitted_at"])
        and payload["current_snapshot"] == fresh_detail["current_snapshot"]
        and payload["review_counts"] == fresh_detail["review_counts"]
        and payload["author_name"] == fresh_detail["author_name"]
    )


def _is_exact_issue_73(
    state: _DurableState,
    *,
    api: _ApiState,
    fixture: _Fixture,
    withdraw,
    start,
) -> bool:
    if withdraw.status_code != 200 or start.status_code != 200:
        return False
    if len(state.cases) != 1:
        return False
    review_case = state.cases[0]
    case_id = review_case[0]
    reviewer_id = review_case[5]
    withdraw_payload = withdraw.json()
    start_payload = start.json()
    notification = state.notifications[0] if len(state.notifications) == 1 else None
    common = (
        state.snapshots == ((fixture.snapshot_id, 1, "8" * 40),)
        and reviewer_id is not None
        and reviewer_id != state.author_id
        and review_case[:8]
        == (
            case_id,
            fixture.submission_id,
            fixture.snapshot_id,
            "open",
            None,
            reviewer_id,
            None,
            None,
        )
        and review_case[8] is not None
        and review_case[9] is None
        and len(state.events) == 4
        and state.events[0][1:6]
        == (
            fixture.submission_id,
            None,
            state.author_id,
            "draft_created",
            {"snapshot_id": fixture.snapshot_id},
        )
        and state.events[1][1:6]
        == (
            fixture.submission_id,
            None,
            state.author_id,
            "submitted",
            {
                "note": "Ready for withdrawal/start serialization.",
                "snapshot_id": fixture.snapshot_id,
                "review_job_id": None,
            },
        )
        and all(item[6] is not None for item in state.events)
        and notification is not None
        and notification[1:8]
        == (
            state.author_id,
            "review_handoff",
            "插件申请已开始审核",
            "审核员已接手你的插件申请，可在申请详情中查看进度。",
            f"review:{fixture.submission_id}:case:{case_id}:started",
            f"/my/plugins?submission={fixture.submission_id}&section=overview",
            False,
        )
        and notification[8] is not None
        and notification[9:] == (None, None)
        and state.jobs == ()
        and all(state.submission[index] is not None for index in (7, 8, 9, 10))
        and _has_response_identity(
            start_payload,
            fixture=fixture,
            case_id=case_id,
        )
        and _response_case_matches(start_payload, review_case)
        and _response_static_fields_match(start_payload, api.author_detail)
        and _response_static_fields_match(withdraw_payload, api.author_detail)
        and start_payload["author_id"] == state.author_id
        and _utc_iso(start_payload["created_at"]) == state.submission[7]
        and _utc_iso(start_payload["submitted_at"]) == state.submission[9]
        and withdraw_payload["author_id"] == state.author_id
        and _utc_iso(withdraw_payload["created_at"]) == state.submission[7]
        and _utc_iso(withdraw_payload["submitted_at"]) == state.submission[9]
        and withdraw_payload["status"] == "closed"
        and withdraw_payload["decision"] == "canceled"
        and withdraw_payload["closed_at"] is not None
        and _utc_iso(withdraw_payload["closed_at"]) == state.submission[10]
        and withdraw_payload["review_progress"] == CLOSED_PROGRESS
        and _utc_iso(withdraw_payload["updated_at"]) is not None
        and _utc_iso(start_payload["updated_at"]) is not None
    )
    if not common:
        return False

    withdrawn_then_started = (
        state.submission[:7]
        == (
            fixture.submission_id,
            state.author_id,
            "in_review",
            "canceled",
            None,
            fixture.snapshot_id,
            case_id,
        )
        and [item[4] for item in state.events]
        == ["draft_created", "submitted", "withdrawn", "review_started"]
        and state.events[2][2] is None
        and state.events[2][3] == state.author_id
        and state.events[2][5]
        == {"note": "Author withdraws this submission."}
        and state.events[3][2] == case_id
        and state.events[3][3] == reviewer_id
        and state.events[3][5]
        == {
            "note": "Reviewer starts this submission.",
            "snapshot_id": fixture.snapshot_id,
        }
        and withdraw_payload["current_review_case_id"] is None
        and _has_response_identity(
            withdraw_payload,
            fixture=fixture,
            case_id=None,
        )
        and start_payload["status"] == "in_review"
        and start_payload["decision"] == "canceled"
        and start_payload["closed_at"] is not None
        and _utc_iso(start_payload["closed_at"]) == state.submission[10]
        and start_payload["review_progress"] == HUMAN_REVIEW_PROGRESS
        and _utc_iso(start_payload["updated_at"]) == state.submission[8]
        and _utc_datetime(state.submission[10])
        <= _utc_datetime(withdraw_payload["updated_at"])
        <= _utc_datetime(state.events[2][6])
        and _utc_datetime(review_case[8])
        <= _utc_datetime(start_payload["updated_at"])
        <= _utc_datetime(state.events[3][6])
        and start_payload["current_review_case_id"] == case_id
        and start_payload["current_review_case"]["status"] == "open"
        and start_payload["current_review_case"]["decision"] is None
    )
    start_response_before_withdraw = (
        start_payload["status"] == "in_review"
        and start_payload["decision"] is None
        and start_payload["closed_at"] is None
        and start_payload["review_progress"] == HUMAN_REVIEW_PROGRESS
        and _utc_datetime(review_case[8])
        <= _utc_datetime(start_payload["updated_at"])
        <= _utc_datetime(state.events[2][6])
        and start_payload["current_review_case_id"] == case_id
        and start_payload["current_review_case"]["status"] == "open"
        and start_payload["current_review_case"]["decision"] is None
    )
    start_response_after_withdraw = (
        start_payload["status"] == "closed"
        and start_payload["decision"] == "canceled"
        and start_payload["closed_at"] is not None
        and _utc_iso(start_payload["closed_at"]) == state.submission[10]
        and start_payload["review_progress"] == CLOSED_PROGRESS
        and _utc_iso(start_payload["updated_at"]) == state.submission[8]
        and start_payload["current_review_case_id"] == case_id
        and start_payload["current_review_case"]["status"] == "open"
        and start_payload["current_review_case"]["decision"] is None
    )
    started_then_withdrawn_without_case_close = (
        state.submission[:7]
        == (
            fixture.submission_id,
            state.author_id,
            "closed",
            "canceled",
            None,
            fixture.snapshot_id,
            case_id,
        )
        and [item[4] for item in state.events]
        == ["draft_created", "submitted", "review_started", "withdrawn"]
        and state.events[2][2] == case_id
        and state.events[2][3] == reviewer_id
        and state.events[2][5]
        == {
            "note": "Reviewer starts this submission.",
            "snapshot_id": fixture.snapshot_id,
        }
        and state.events[3][2] is None
        and state.events[3][3] == state.author_id
        and state.events[3][5]
        == {"note": "Author withdraws this submission."}
        and withdraw_payload["current_review_case_id"] == case_id
        and _has_response_identity(
            withdraw_payload,
            fixture=fixture,
            case_id=case_id,
        )
        and withdraw_payload["current_review_case"]["status"] == "open"
        and withdraw_payload["current_review_case"]["decision"] is None
        and _response_case_matches(withdraw_payload, review_case)
        and _utc_iso(withdraw_payload["updated_at"]) == state.submission[8]
        and _utc_datetime(state.submission[10])
        <= _utc_datetime(withdraw_payload["updated_at"])
        <= _utc_datetime(state.events[3][6])
        and (start_response_before_withdraw or start_response_after_withdraw)
    )
    return withdrawn_then_started or started_then_withdrawn_without_case_close


async def test_withdraw_crossed_with_start_converges_to_a_sequential_control(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
):
    system = real_sqlite_market
    gate = _install_external_auth(monkeypatch)

    for attempt in range(16):
        fixture = await _create_submitted(
            system,
            slug=f"withdraw_start_concurrent_{attempt}",
        )
        gate.arm()
        withdraw_task = asyncio.create_task(_withdraw(system, fixture))
        start_task = asyncio.create_task(_start(system, fixture))
        tasks = (withdraw_task, start_task)
        try:
            withdraw, start = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        assert gate.released_arrivals == frozenset({AUTHOR_TOKEN, REVIEWER_TOKEN})
        assert sorted(gate.arrivals) == sorted([AUTHOR_TOKEN, REVIEWER_TOKEN])
        evidence = {
            "attempt": attempt,
            "withdraw": (withdraw.status_code, withdraw.text),
            "start": (start.status_code, start.text),
        }
        assert withdraw.status_code < 500, evidence
        assert start.status_code < 500, evidence

        await system.engine.dispose()
        state = await _durable_state(system, fixture)
        api = await _api_state(system, fixture)
        _assert_api_matches_database(api, state)

        exact_issue_73 = _is_exact_issue_73(
            state,
            api=api,
            fixture=fixture,
            withdraw=withdraw,
            start=start,
        )
        if exact_issue_73:
            frozen_state = state
            frozen_api = api
            case_id = state.cases[0][0]
            retry_start = await _start(system, fixture)
            if state.submission[2] == "in_review":
                assert retry_start.status_code == 200, retry_start.text
                assert retry_start.json()["status"] == "in_review"
                assert retry_start.json()["decision"] == "canceled"
                assert retry_start.json()["closed_at"] is not None
                assert retry_start.json()["current_review_case_id"] == case_id
                assert retry_start.json()["current_review_case"]["status"] == "open"
            else:
                assert retry_start.status_code == 409, retry_start.text
                assert "已关闭的申请不能开始审核" in retry_start.json()["detail"]

            await system.engine.dispose()
            state_after_retry = await _durable_state(system, fixture)
            api_after_retry = await _api_state(system, fixture)
            assert state_after_retry == frozen_state
            assert api_after_retry == frozen_api
            _assert_api_matches_database(api_after_retry, state_after_retry)
            await assert_real_sqlite_is_healthy(system)
            raise WithdrawStartTorn(
                "both public requests returned 200 and persisted one of GitHub "
                "#73's two exact torn states: canceled/in_review with an open "
                "case, or closed/canceled pointing at a still-open case; a start "
                "retry does not mutate or converge the durable state"
            )

        if withdraw.status_code == 200 and start.status_code == 409:
            _assert_withdraw_then_start(state, fixture=fixture)
            _assert_withdraw_response(withdraw, fixture=fixture, case_id=None)
            assert "状态或快照已变化" in start.json()["detail"]
            terminal = True
        elif start.status_code == 200 and withdraw.status_code == 409:
            _assert_start_only(state, fixture=fixture)
            case_id = state.cases[0][0]
            _assert_start_response(start, fixture=fixture, case_id=case_id)
            assert "状态已变化" in withdraw.json()["detail"]
            terminal = False
        elif start.status_code == withdraw.status_code == 200:
            _assert_start_then_withdraw(state, fixture=fixture)
            case_id = state.cases[0][0]
            _assert_start_response(start, fixture=fixture, case_id=case_id)
            _assert_withdraw_response(withdraw, fixture=fixture, case_id=case_id)
            terminal = True
        else:
            raise AssertionError(f"unexpected response pair: {evidence!r}")

        frozen_state = state
        frozen_api = api
        retry_start = await _start(system, fixture)
        if terminal:
            retry_withdraw = await _withdraw(system, fixture)
            assert retry_start.status_code == 409, retry_start.text
            assert "已关闭的申请不能开始审核" in retry_start.json()["detail"]
            assert retry_withdraw.status_code == 409, retry_withdraw.text
            assert "已关闭的申请不能撤回" in retry_withdraw.json()["detail"]
        else:
            assert retry_start.status_code == 200, retry_start.text
            assert retry_start.json()["current_review_case_id"] == state.cases[0][0]

        await system.engine.dispose()
        state_after_retry = await _durable_state(system, fixture)
        api_after_retry = await _api_state(system, fixture)
        assert state_after_retry == frozen_state
        assert api_after_retry == frozen_api
        _assert_api_matches_database(api_after_retry, state_after_retry)
        await assert_real_sqlite_is_healthy(system)
