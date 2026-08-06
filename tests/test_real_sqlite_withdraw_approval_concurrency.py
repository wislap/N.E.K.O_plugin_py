from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.core import security as security_module
from app.models import (
    Notification,
    Plugin,
    PluginReviewCase,
    PluginReviewComment,
    PluginReviewEvent,
    PluginStatus,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewCaseStatus,
    ReviewDecision,
    ReviewEventType,
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    SubmissionStatus,
    User,
)
from tests.review_test_helpers import record_deterministic_review_evidence
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    authorization,
    real_sqlite_market,  # noqa: F401
)

pytestmark = pytest.mark.asyncio
AUTHOR_TOKEN = "withdraw-approval-author-token"
REVIEWER_TOKEN = "withdraw-approval-reviewer-token"
AUTHOR_AUTH_USER_ID = "auth-withdraw-approval-author"
REVIEWER_AUTH_USER_ID = "auth-withdraw-approval-reviewer"
SLUG = "withdraw_approval_race"


class _ExternalAuthArrivalGate:
    """Release only after both public requests reach external Auth."""

    def __init__(self) -> None:
        self.armed = False
        self.arrivals: list[str] = []
        self.released_arrivals: frozenset[str] | None = None
        self._barrier = asyncio.Barrier(2)

    def arm(self) -> None:
        assert not self.armed
        self.armed = True

    async def observe(self, token: str) -> None:
        if not self.armed or token not in {AUTHOR_TOKEN, REVIEWER_TOKEN}:
            return
        self.arrivals.append(token)
        await asyncio.wait_for(self._barrier.wait(), timeout=5)
        self.released_arrivals = frozenset(self.arrivals)
        self.armed = False


def _introspection(
    *,
    auth_user_id: str,
    identity_id: str,
    username: str,
) -> dict:
    return {
        "active": True,
        "sub": auth_user_id,
        "scope": "openid email profile",
        "client_id": "neko-plugin-market-web-dev",
        "ext": {
            "sub": auth_user_id,
            "auth_user_id": auth_user_id,
            "identity_id": identity_id,
            "email": f"{username}@example.test",
            "email_verified": True,
            "name": username,
            "preferred_username": username,
        },
    }


def _assert_terminal_response(
    payload: dict,
    *,
    submission_id: int,
    snapshot_id: int,
    case_id: int,
    decision: str,
    plugin_id: int | None,
    case_decisions: set[str],
) -> None:
    assert payload["id"] == submission_id
    assert payload["status"] == "closed"
    assert payload["decision"] == decision
    assert payload["plugin_id"] == plugin_id
    assert payload["current_snapshot_id"] == snapshot_id
    assert payload["current_review_case_id"] == case_id
    assert payload["current_snapshot"]["id"] == snapshot_id
    assert payload["current_snapshot"]["submission_id"] == submission_id
    assert payload["current_snapshot"]["plugin_slug"] == SLUG
    current_case = payload["current_review_case"]
    assert current_case["id"] == case_id
    assert current_case["submission_id"] == submission_id
    assert current_case["snapshot_id"] == snapshot_id
    assert current_case["status"] == "closed"
    assert current_case["decision"] in case_decisions
    assert current_case["comments"] == []


def _durable_facts(
    *,
    submission: PluginSubmission,
    review_case: PluginReviewCase,
    review_cases: list[PluginReviewCase],
    comments: list[PluginReviewComment],
    snapshots: list[PluginSubmissionSnapshot],
    evidence: list[ReviewEvidenceRun],
    evidence_findings: list[ReviewEvidenceFinding],
    events: list[PluginReviewEvent],
    notifications: list[Notification],
    plugins: list[Plugin],
) -> dict:
    return {
        "submission": (
            submission.id,
            submission.status.value,
            submission.decision.value if submission.decision else None,
            submission.plugin_id,
            submission.current_snapshot_id,
            submission.current_review_case_id,
        ),
        "review_case": (
            review_case.id,
            review_case.status.value,
            review_case.decision.value if review_case.decision else None,
            review_case.snapshot_id,
        ),
        "review_case_ids": sorted(item.id for item in review_cases),
        "comment_ids": sorted(item.id for item in comments),
        "snapshots": sorted(
            (item.id, item.submission_id, item.revision_number, item.resolved_commit)
            for item in snapshots
        ),
        "evidence": sorted(
            (
                item.id,
                item.snapshot_id,
                item.status.value,
                item.check_id,
                item.provider,
                item.external_run_id,
                item.commit_sha,
                item.config_version,
                item.report_digest,
            )
            for item in evidence
        ),
        "evidence_findings": sorted(
            (item.id, item.run_id, item.fingerprint, item.message)
            for item in evidence_findings
        ),
        "event_ids": sorted(item.id for item in events),
        "notification_ids": sorted(item.id for item in notifications),
        "plugins": sorted(
            (item.id, item.slug, item.status.value) for item in plugins
        ),
    }


async def test_withdraw_crossed_with_approval_has_one_durable_terminal_winner(
    real_sqlite_market: RealSqliteMarket,  # noqa: F811
    monkeypatch,
):
    """Author withdrawal and reviewer approval cannot both close one case."""
    system = real_sqlite_market
    auth_gate = _ExternalAuthArrivalGate()
    claims = {
        AUTHOR_TOKEN: _introspection(
            auth_user_id=AUTHOR_AUTH_USER_ID,
            identity_id="kratos-withdraw-approval-author",
            username="withdraw-approval-author",
        ),
        REVIEWER_TOKEN: _introspection(
            auth_user_id=REVIEWER_AUTH_USER_ID,
            identity_id="kratos-withdraw-approval-reviewer",
            username="withdraw-approval-reviewer",
        ),
    }

    async def fake_introspect(token: str) -> dict:
        await auth_gate.observe(token)
        return claims.get(token, {"active": False})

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

    author_headers = authorization(AUTHOR_TOKEN)
    reviewer_headers = authorization(REVIEWER_TOKEN)
    draft_response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=author_headers,
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{SLUG}",
            "plugin_name": "Withdraw Approval Race",
            "plugin_slug": SLUG,
            "description": "Withdrawal must serialize with approval.",
            "submitted_ref": "main",
            "resolved_commit": "e" * 40,
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    submission_id = draft_response.json()["id"]
    submitted_response = await system.client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=author_headers,
        json={"note": "Ready for withdrawal/approval serialization."},
    )
    assert submitted_response.status_code == 200, submitted_response.text
    snapshot_id = submitted_response.json()["current_snapshot_id"]

    async with system.sessions() as database:
        await record_deterministic_review_evidence(database, snapshot_id)

    started_response = await system.client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=reviewer_headers,
        json={"note": "Start the withdrawal/approval terminal race."},
    )
    assert started_response.status_code == 200, started_response.text
    case_id = started_response.json()["current_review_case_id"]
    approval_gate = await system.client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/approval-gate",
        headers=reviewer_headers,
    )
    assert approval_gate.status_code == 200, approval_gate.text
    assert approval_gate.json()["can_approve"] is True, approval_gate.text

    initial_notifications = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    assert initial_notifications.status_code == 200
    assert [item["title"] for item in initial_notifications.json()] == [
        "插件申请已开始审核"
    ]

    client_barrier = asyncio.Barrier(2)

    async def withdraw_submission():
        await client_barrier.wait()
        return await system.client.post(
            f"/api/v1/review/submissions/{submission_id}/withdraw",
            headers=author_headers,
            json={"note": "Author withdraws only if the case is still open."},
        )

    async def approve_case():
        await client_barrier.wait()
        return await system.client.post(
            f"/api/v1/admin/review/cases/{case_id}/approve",
            headers=reviewer_headers,
            json={"summary": "Reviewer approves only if the case is still open."},
        )

    auth_gate.arm()
    withdraw_response, approve_response = await asyncio.gather(
        withdraw_submission(),
        approve_case(),
    )
    assert auth_gate.arrivals == [AUTHOR_TOKEN, REVIEWER_TOKEN] or (
        auth_gate.arrivals == [REVIEWER_TOKEN, AUTHOR_TOKEN]
    )
    assert auth_gate.released_arrivals == frozenset(
        {AUTHOR_TOKEN, REVIEWER_TOKEN}
    )
    response_evidence = {
        "withdraw": (withdraw_response.status_code, withdraw_response.text),
        "approve": (approve_response.status_code, approve_response.text),
    }
    assert withdraw_response.status_code < 500, response_evidence
    assert approve_response.status_code < 500, response_evidence

    await system.engine.dispose()
    detail_response = await system.client.get(
        f"/api/v1/admin/review/submissions/{submission_id}",
        headers=reviewer_headers,
    )
    timeline_response = await system.client.get(
        f"/api/v1/review/submissions/{submission_id}/timeline",
        headers=author_headers,
    )
    workspace_response = await system.client.get(
        f"/api/v1/review/submissions/{submission_id}/workspace",
        headers=author_headers,
    )
    notification_response = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    plugin_response = await system.client.get(f"/api/v1/plugins/slug/{SLUG}")
    assert detail_response.status_code == 200, detail_response.text
    assert timeline_response.status_code == 200, timeline_response.text
    assert workspace_response.status_code == 200, workspace_response.text
    assert notification_response.status_code == 200, notification_response.text

    detail = detail_response.json()
    timeline = timeline_response.json()
    workspace = workspace_response.json()
    api_notifications = notification_response.json()

    async with system.sessions() as database:
        author_id = await database.scalar(
            select(User.id).where(User.auth_user_id == AUTHOR_AUTH_USER_ID)
        )
        submission = await database.get(PluginSubmission, submission_id)
        review_case = await database.get(PluginReviewCase, case_id)
        review_cases = (
            await database.execute(
                select(PluginReviewCase).where(
                    PluginReviewCase.submission_id == submission_id
                )
            )
        ).scalars().all()
        comments = (
            await database.execute(
                select(PluginReviewComment).where(
                    PluginReviewComment.case_id == case_id
                )
            )
        ).scalars().all()
        events = (
            await database.execute(
                select(PluginReviewEvent)
                .where(PluginReviewEvent.submission_id == submission_id)
                .order_by(PluginReviewEvent.id)
            )
        ).scalars().all()
        plugins = (
            await database.execute(select(Plugin).where(Plugin.slug == SLUG))
        ).scalars().all()
        notifications = (
            await database.execute(
                select(Notification)
                .where(Notification.user_id == author_id)
                .order_by(Notification.id)
            )
        ).scalars().all()
        snapshots = (
            await database.execute(
                select(PluginSubmissionSnapshot).where(
                    PluginSubmissionSnapshot.submission_id == submission_id
                )
            )
        ).scalars().all()
        evidence = (
            await database.execute(
                select(ReviewEvidenceRun).where(
                    ReviewEvidenceRun.snapshot_id == snapshot_id
                )
            )
        ).scalars().all()
        evidence_findings = (
            await database.execute(
                select(ReviewEvidenceFinding).where(
                    ReviewEvidenceFinding.run_id.in_([item.id for item in evidence])
                )
            )
        ).scalars().all()

    assert author_id is not None
    assert submission is not None
    assert review_case is not None
    assert len(review_cases) == 1
    assert comments == []
    assert [item.id for item in snapshots] == [snapshot_id]
    assert len(evidence) == 1
    assert evidence[0].snapshot_id == snapshot_id
    assert evidence[0].status.value == "passed"
    assert evidence_findings == []
    assert detail["status"] == submission.status.value
    assert detail["decision"] == (
        submission.decision.value if submission.decision else None
    )
    assert detail["plugin_id"] == submission.plugin_id
    assert detail["current_snapshot_id"] == snapshot_id
    assert detail["current_review_case_id"] == review_case.id == case_id
    assert len(detail["review_cases"]) == 1
    assert detail["current_review_case"]["status"] == review_case.status.value
    assert detail["current_review_case"]["decision"] == (
        review_case.decision.value if review_case.decision else None
    )
    assert workspace["submission"]["status"] == submission.status.value
    assert workspace["submission"]["decision"] == detail["decision"]
    assert workspace["overview"]["next_actor"] == "none"
    assert workspace["overview"]["action_count"] == 0
    assert workspace["feedback"] == []

    assert [item["id"] for item in detail["events"]] == [
        item.id for item in events
    ]
    assert [item["event_type"] for item in detail["events"]] == [
        item.event_type.value for item in events
    ]
    durable_review_pairs = {
        (item.event_type.value, item.id) for item in events
    }
    timeline_review_items = [
        item
        for item in timeline
        if item["kind"] in {event.value for event in ReviewEventType}
    ]
    timeline_review_pairs = {
        (item["kind"], item["source_id"])
        for item in timeline_review_items
    }
    workspace_review_items = [
        item
        for group in workspace["activity"]["groups"]
        for item in group["items"]
        if item["kind"] in {event.value for event in ReviewEventType}
    ]
    workspace_review_pairs = {
        (item["kind"], item["source_id"])
        for item in workspace_review_items
    }
    assert len(timeline_review_items) == len(events)
    assert len(workspace_review_items) == len(events)
    assert timeline_review_pairs == durable_review_pairs
    assert workspace_review_pairs == durable_review_pairs

    database_notifications_by_id = {item.id: item for item in notifications}
    api_notifications_by_id = {item["id"]: item for item in api_notifications}
    assert len(api_notifications) == len(notifications)
    assert len(api_notifications_by_id) == len(api_notifications)
    assert set(api_notifications_by_id) == set(database_notifications_by_id)
    for notification_id, durable in database_notifications_by_id.items():
        projected = api_notifications_by_id[notification_id]
        assert projected["user_id"] == durable.user_id == author_id
        assert projected["type"] == durable.type == "review_handoff"
        assert projected["title"] == durable.title
        assert projected["content"] == durable.content
        assert projected["target_url"] == durable.target_url
        assert projected["is_read"] == durable.is_read is False

    durable_facts_before_retry = _durable_facts(
        submission=submission,
        review_case=review_case,
        review_cases=review_cases,
        comments=comments,
        snapshots=snapshots,
        evidence=evidence,
        evidence_findings=evidence_findings,
        events=events,
        notifications=notifications,
        plugins=plugins,
    )

    await assert_real_sqlite_is_healthy(system)

    withdraw_won = withdraw_response.status_code == 200
    approval_won = approve_response.status_code == 200
    event_types = [item.event_type for item in events]
    notification_titles = [item.title for item in notifications]

    if withdraw_won and approval_won:
        withdraw_payload = withdraw_response.json()
        approve_payload = approve_response.json()
        _assert_terminal_response(
            withdraw_payload,
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            case_id=case_id,
            decision="canceled",
            plugin_id=None,
            case_decisions={"approved", "canceled"},
        )
        _assert_terminal_response(
            approve_payload,
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            case_id=case_id,
            decision="approved",
            plugin_id=approve_payload["plugin_id"],
            case_decisions={"approved"},
        )
        assert submission.status == SubmissionStatus.CLOSED
        assert review_case.status == ReviewCaseStatus.CLOSED
        assert submission.decision == review_case.decision == ReviewDecision.APPROVED
        assert len(plugins) == 1
        assert plugins[0].status == PluginStatus.APPROVED
        assert submission.plugin_id == plugins[0].id
        assert plugin_response.status_code == 200
        assert plugin_response.json()["id"] == plugins[0].id
        assert approve_payload["plugin_id"] == plugins[0].id
        assert event_types[:3] == [
            ReviewEventType.DRAFT_CREATED,
            ReviewEventType.SUBMITTED,
            ReviewEventType.REVIEW_STARTED,
        ]
        assert set(event_types[3:]) == {
            ReviewEventType.WITHDRAWN,
            ReviewEventType.APPROVED,
        }
        assert len(event_types) == 5
        assert notification_titles == [
            "插件申请已开始审核",
            "插件申请已通过",
        ]
        assert {item.dedupe_key for item in notifications} == {
            f"review:{submission_id}:case:{case_id}:started",
            f"review:{submission_id}:case:{case_id}:approved",
        }
        pytest.xfail(
            "GitHub #66: withdrawal and approval both win the same open review "
            "case and persist both terminal event streams"
        )

    assert withdraw_won != approval_won, response_evidence
    if withdraw_won:
        assert approve_response.status_code in {400, 409}, response_evidence
        _assert_terminal_response(
            withdraw_response.json(),
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            case_id=case_id,
            decision="canceled",
            plugin_id=None,
            case_decisions={"canceled"},
        )
        assert submission.status == SubmissionStatus.CLOSED
        assert submission.decision == ReviewDecision.CANCELED
        assert submission.plugin_id is None
        assert review_case.status == ReviewCaseStatus.CLOSED
        assert review_case.decision == ReviewDecision.CANCELED
        assert plugins == []
        assert plugin_response.status_code == 404
        assert event_types == [
            ReviewEventType.DRAFT_CREATED,
            ReviewEventType.SUBMITTED,
            ReviewEventType.REVIEW_STARTED,
            ReviewEventType.WITHDRAWN,
        ]
        assert notification_titles == ["插件申请已开始审核"]
        assert [item.dedupe_key for item in notifications] == [
            f"review:{submission_id}:case:{case_id}:started"
        ]
        retry_response = await system.client.post(
            f"/api/v1/admin/review/cases/{case_id}/approve",
            headers=reviewer_headers,
            json={"summary": "Stale approval retry after withdrawal."},
        )
    else:
        assert withdraw_response.status_code in {400, 409}, response_evidence
        assert submission.status == SubmissionStatus.CLOSED
        assert submission.decision == ReviewDecision.APPROVED
        assert submission.plugin_id == plugins[0].id
        assert review_case.status == ReviewCaseStatus.CLOSED
        assert review_case.decision == ReviewDecision.APPROVED
        assert len(plugins) == 1
        assert plugins[0].status == PluginStatus.APPROVED
        assert plugin_response.status_code == 200
        assert plugin_response.json()["id"] == plugins[0].id
        _assert_terminal_response(
            approve_response.json(),
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            case_id=case_id,
            decision="approved",
            plugin_id=plugins[0].id,
            case_decisions={"approved"},
        )
        assert event_types == [
            ReviewEventType.DRAFT_CREATED,
            ReviewEventType.SUBMITTED,
            ReviewEventType.REVIEW_STARTED,
            ReviewEventType.APPROVED,
        ]
        assert notification_titles == [
            "插件申请已开始审核",
            "插件申请已通过",
        ]
        assert [item.dedupe_key for item in notifications] == [
            f"review:{submission_id}:case:{case_id}:started",
            f"review:{submission_id}:case:{case_id}:approved",
        ]
        retry_response = await system.client.post(
            f"/api/v1/review/submissions/{submission_id}/withdraw",
            headers=author_headers,
            json={"note": "Stale withdrawal retry after approval."},
        )

    assert retry_response.status_code in {400, 409}, retry_response.text
    retry_detail = retry_response.json()["detail"]
    assert isinstance(retry_detail, str)
    assert any(
        marker in retry_detail
        for marker in ("已关闭", "不能撤回", "状态已变化")
    ), retry_detail
    await system.engine.dispose()
    detail_after_retry = await system.client.get(
        f"/api/v1/admin/review/submissions/{submission_id}",
        headers=reviewer_headers,
    )
    timeline_after_retry = await system.client.get(
        f"/api/v1/review/submissions/{submission_id}/timeline",
        headers=author_headers,
    )
    workspace_after_retry = await system.client.get(
        f"/api/v1/review/submissions/{submission_id}/workspace",
        headers=author_headers,
    )
    notifications_after_retry = await system.client.get(
        "/api/v1/notifications",
        headers=author_headers,
    )
    plugin_after_retry = await system.client.get(f"/api/v1/plugins/slug/{SLUG}")
    assert detail_after_retry.status_code == 200
    assert timeline_after_retry.status_code == 200
    assert workspace_after_retry.status_code == 200
    assert notifications_after_retry.status_code == 200
    assert detail_after_retry.json() == detail
    assert timeline_after_retry.json() == timeline
    assert workspace_after_retry.json() == workspace
    assert notifications_after_retry.json() == api_notifications
    assert plugin_after_retry.status_code == plugin_response.status_code
    if plugin_response.status_code == 200:
        assert plugin_after_retry.json() == plugin_response.json()

    async with system.sessions() as database:
        submission_after_retry = await database.get(PluginSubmission, submission_id)
        review_case_after_retry = await database.get(PluginReviewCase, case_id)
        review_cases_after_retry = (
            await database.execute(
                select(PluginReviewCase).where(
                    PluginReviewCase.submission_id == submission_id
                )
            )
        ).scalars().all()
        comments_after_retry = (
            await database.execute(
                select(PluginReviewComment).where(
                    PluginReviewComment.case_id == case_id
                )
            )
        ).scalars().all()
        snapshots_after_retry = (
            await database.execute(
                select(PluginSubmissionSnapshot).where(
                    PluginSubmissionSnapshot.submission_id == submission_id
                )
            )
        ).scalars().all()
        evidence_after_retry = (
            await database.execute(
                select(ReviewEvidenceRun).where(
                    ReviewEvidenceRun.snapshot_id == snapshot_id
                )
            )
        ).scalars().all()
        evidence_findings_after_retry = (
            await database.execute(
                select(ReviewEvidenceFinding).where(
                    ReviewEvidenceFinding.run_id.in_(
                        [item.id for item in evidence_after_retry]
                    )
                )
            )
        ).scalars().all()
        events_after_retry = (
            await database.execute(
                select(PluginReviewEvent).where(
                    PluginReviewEvent.submission_id == submission_id
                )
            )
        ).scalars().all()
        notifications_after_retry_db = (
            await database.execute(
                select(Notification).where(Notification.user_id == author_id)
            )
        ).scalars().all()
        plugins_after_retry = (
            await database.execute(select(Plugin).where(Plugin.slug == SLUG))
        ).scalars().all()
    assert submission_after_retry is not None
    assert review_case_after_retry is not None
    assert _durable_facts(
        submission=submission_after_retry,
        review_case=review_case_after_retry,
        review_cases=review_cases_after_retry,
        comments=comments_after_retry,
        snapshots=snapshots_after_retry,
        evidence=evidence_after_retry,
        evidence_findings=evidence_findings_after_retry,
        events=events_after_retry,
        notifications=notifications_after_retry_db,
        plugins=plugins_after_retry,
    ) == durable_facts_before_retry
    await assert_real_sqlite_is_healthy(system)
