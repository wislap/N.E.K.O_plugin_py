from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.database import Base
from app.models.conversation import (
    Conversation,
    ConversationMessage,
    ModerationAction,
    PluginIssue,
    PluginIssueModerationEvent,
)
from app.models.conversation import PluginIssueState
from app.models.plugin import Plugin, PluginStatus
from app.models.notification import Notification
from app.models.user import User
from app.services.plugin_issue_service import IssueClosedError, plugin_issue_service
from app.services.plugin_service import PluginService
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


def authorization(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def test_user_creates_issue_and_anonymous_reader_sees_the_conversation(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "issue_plugin_author",
        "issue-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "issue_reporter",
        "issue-reporter@example.com",
    )
    reporter.display_name = "Issue Reporter"
    plugin = await make_plugin(author=plugin_author, slug="issue_plugin")

    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "安装后无法加载插件",
            "body": "N.E.K.O 重新启动后提示入口文件不存在。",
            "client_request_id": str(uuid4()),
        },
    )

    assert created.status_code == 201
    issue = created.json()
    assert issue["plugin_id"] == plugin.id
    assert issue["title"] == "安装后无法加载插件"
    assert issue["state"] == "open"
    assert issue["message_count"] == 1
    assert issue["author"] == {
        "id": reporter.id,
        "username": "issue_reporter",
        "display_name": "Issue Reporter",
        "avatar_url": None,
    }
    assert issue["capabilities"] == {
        "can_reply": True,
        "can_close": True,
        "can_reopen": False,
        "can_moderate": False,
        "can_hide": False,
        "can_unhide": False,
    }

    author_notifications = await client.get(
        "/api/v1/notifications",
        headers=authorization(plugin_author.username),
    )
    assert author_notifications.status_code == 200
    assert author_notifications.json()[0]["type"] == "plugin_issue.created"
    assert author_notifications.json()[0]["target_url"] == (
        f"/plugin/{plugin.id}?tab=issues&issue={issue['id']}"
    )

    listed = await client.get(f"/api/v1/plugins/{plugin.id}/issues")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == issue["id"]

    detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}"
    )
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["capabilities"] == {
        "can_reply": False,
        "can_close": False,
        "can_reopen": False,
        "can_moderate": False,
        "can_hide": False,
        "can_unhide": False,
    }
    assert payload["messages"][0]["body"] == "N.E.K.O 重新启动后提示入口文件不存在。"
    assert payload["messages"][0]["reply_to"] is None
    assert "email" not in payload["messages"][0]["author"]


async def test_reply_replay_is_idempotent_and_keeps_a_flat_reference(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "reply_plugin_author",
        "reply-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "reply_reporter",
        "reply-reporter@example.com",
    )
    plugin = await make_plugin(author=plugin_author, slug="reply_plugin")
    issue_request_id = str(uuid4())
    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "配置保存失败",
            "body": "保存后重新打开会恢复默认值。",
            "client_request_id": issue_request_id,
        },
    )
    assert created.status_code == 201
    issue = created.json()
    first_message = issue["messages"][0]
    message_request_id = str(uuid4())
    request = {
        "body": "请提供 N.E.K.O 版本和日志中的错误编号。",
        "reply_to_id": first_message["id"],
        "client_message_id": message_request_id,
    }

    reply = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages",
        headers=authorization(plugin_author.username),
        json=request,
    )
    replay = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages",
        headers=authorization(plugin_author.username),
        json=request,
    )

    assert reply.status_code == 201
    assert replay.status_code == 201
    assert replay.json()["id"] == reply.json()["id"]
    assert reply.json()["reply_to"] == {
        "id": first_message["id"],
        "author": first_message["author"],
        "body": "保存后重新打开会恢复默认值。",
        "is_hidden": False,
    }

    reporter_notifications = await client.get(
        "/api/v1/notifications",
        headers=authorization(reporter.username),
    )
    assert reporter_notifications.status_code == 200
    assert reporter_notifications.json()[0]["type"] == "plugin_issue.message"

    conflict = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages",
        headers=authorization(plugin_author.username),
        json={**request, "body": "同一个键不能换成另一段正文。"},
    )
    assert conflict.status_code == 409

    detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}"
    )
    assert detail.status_code == 200
    assert detail.json()["message_count"] == 2
    assert len(detail.json()["messages"]) == 2

    closed = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/close",
        headers=authorization(plugin_author.username),
    )
    assert closed.status_code == 200
    replay_after_close = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages",
        headers=authorization(plugin_author.username),
        json=request,
    )
    assert replay_after_close.status_code == 201
    assert replay_after_close.json()["id"] == reply.json()["id"]


async def test_issue_lifecycle_enforces_owner_permissions_and_closed_gate(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "lifecycle_plugin_author",
        "lifecycle-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "lifecycle_reporter",
        "lifecycle-reporter@example.com",
    )
    outsider = await create_test_user(
        db_session,
        "lifecycle_outsider",
        "lifecycle-outsider@example.com",
    )
    plugin = await make_plugin(author=plugin_author, slug="lifecycle_plugin")
    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "Issue 状态测试",
            "body": "创建一条等待关闭的问题。",
            "client_request_id": str(uuid4()),
        },
    )
    issue_id = created.json()["id"]

    forbidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/close",
        headers=authorization(outsider.username),
    )
    assert forbidden.status_code == 403

    closed = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/close",
        headers=authorization(reporter.username),
    )
    assert closed.status_code == 200
    assert closed.json()["state"] == "closed"
    assert closed.json()["capabilities"]["can_reopen"] is True

    rejected_message = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/messages",
        headers=authorization(outsider.username),
        json={
            "body": "关闭后不能继续回复。",
            "client_message_id": str(uuid4()),
        },
    )
    assert rejected_message.status_code == 409

    reopened = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/reopen",
        headers=authorization(plugin_author.username),
    )
    assert reopened.status_code == 200
    assert reopened.json()["state"] == "open"
    assert reopened.json()["capabilities"]["can_close"] is True

    accepted_message = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/messages",
        headers=authorization(outsider.username),
        json={
            "body": "重开后可以继续回复。",
            "client_message_id": str(uuid4()),
        },
    )
    assert accepted_message.status_code == 201


async def test_capabilities_do_not_offer_writes_to_unverified_users(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
    monkeypatch,
):
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", True)
    plugin_author = await create_test_user(
        db_session,
        "capability_plugin_author",
        "capability-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "capability_reporter",
        "capability-reporter@example.com",
    )
    unverified = await create_test_user(
        db_session,
        "capability_unverified",
        "capability-unverified@example.com",
        is_admin=True,
        email_verified=False,
    )
    plugin = await make_plugin(author=plugin_author, slug="capability_plugin")
    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "能力提示必须和写接口一致",
            "body": "未验证用户不应该看到可写能力。",
            "client_request_id": str(uuid4()),
        },
    )

    detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{created.json()['id']}",
        headers=authorization(unverified.username),
    )

    assert detail.status_code == 200
    assert detail.json()["capabilities"] == {
        "can_reply": False,
        "can_close": False,
        "can_reopen": False,
        "can_moderate": False,
        "can_hide": False,
        "can_unhide": False,
    }
    listed = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(unverified.username),
    )
    assert listed.status_code == 200
    assert listed.json()["can_create"] is False


async def test_admin_hides_message_without_breaking_public_conversation_history(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "moderation_plugin_author",
        "moderation-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "moderation_reporter",
        "moderation-reporter@example.com",
    )
    admin = await create_test_user(
        db_session,
        "moderation_admin",
        "moderation-admin@example.com",
        is_admin=True,
    )
    plugin = await make_plugin(author=plugin_author, slug="moderation_plugin")
    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "需要管理员处理的留言",
            "body": "这段原文会被隐藏，但记录仍应存在。",
            "client_request_id": str(uuid4()),
        },
    )
    issue = created.json()
    message_id = issue["messages"][0]["id"]

    forbidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages/{message_id}/hide",
        headers=authorization(plugin_author.username),
        json={"reason": "插件作者不能代替管理员隐藏"},
    )
    assert forbidden.status_code == 403

    hidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages/{message_id}/hide",
        headers=authorization(admin.username),
        json={"reason": "包含不适合公开展示的内容"},
    )
    assert hidden.status_code == 200
    assert hidden.json()["is_hidden"] is True
    assert hidden.json()["body"] == "这段原文会被隐藏，但记录仍应存在。"
    assert hidden.json()["can_unhide"] is True

    anonymous_detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}"
    )
    public_message = anonymous_detail.json()["messages"][0]
    assert public_message["id"] == message_id
    assert public_message["is_hidden"] is True
    assert public_message["body"] is None

    admin_detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}",
        headers=authorization(admin.username),
    )
    assert admin_detail.json()["messages"][0]["body"] == "这段原文会被隐藏，但记录仍应存在。"

    restored = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue['id']}/messages/{message_id}/unhide",
        headers=authorization(admin.username),
    )
    assert restored.status_code == 200
    assert restored.json()["is_hidden"] is False
    assert restored.json()["body"] == "这段原文会被隐藏，但记录仍应存在。"


async def test_admin_hides_and_restores_an_entire_issue(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "hidden_issue_plugin_author",
        "hidden-issue-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "hidden_issue_reporter",
        "hidden-issue-reporter@example.com",
    )
    admin = await create_test_user(
        db_session,
        "hidden_issue_admin",
        "hidden-issue-admin@example.com",
        is_admin=True,
    )
    plugin = await make_plugin(author=plugin_author, slug="hidden_issue_plugin")
    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "标题中包含不适合公开展示的内容",
            "body": "隐藏整个 Issue 时，这段正文也不能继续公开。",
            "client_request_id": str(uuid4()),
        },
    )
    issue_id = created.json()["id"]

    forbidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/hide",
        headers=authorization(plugin_author.username),
        json={"reason": "插件作者不能执行平台审核隐藏"},
    )
    assert forbidden.status_code == 403

    hidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/hide",
        headers=authorization(admin.username),
        json={"reason": "标题包含不适合公开展示的内容"},
    )
    assert hidden.status_code == 200
    assert hidden.json()["is_hidden"] is True
    assert hidden.json()["title"] == "标题中包含不适合公开展示的内容"
    assert hidden.json()["capabilities"]["can_unhide"] is True

    repeated_hide = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/hide",
        headers=authorization(admin.username),
        json={"reason": "客户端重试不应重复记录审核事件"},
    )
    assert repeated_hide.status_code == 200
    assert repeated_hide.json()["is_hidden"] is True

    redacted_notifications = list(
        (
            await db_session.execute(
                select(Notification).where(
                    Notification.target_url
                    == f"/plugin/{plugin.id}?tab=issues&issue={issue_id}"
                )
            )
        ).scalars()
    )
    assert redacted_notifications
    assert all(
        notification.title_key == "notifications.plugin_issue_hidden.title"
        and notification.content_key == "notifications.plugin_issue_hidden.content"
        and notification.title_params is None
        and notification.content_params is None
        and "标题中包含不适合公开展示的内容"
        not in f"{notification.title}\n{notification.content or ''}"
        for notification in redacted_notifications
    )

    anonymous_list = await client.get(f"/api/v1/plugins/{plugin.id}/issues")
    public_summary = anonymous_list.json()["items"][0]
    assert public_summary["id"] == issue_id
    assert public_summary["is_hidden"] is True
    assert public_summary["title"] is None

    anonymous_detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}"
    )
    assert anonymous_detail.json()["title"] is None
    assert anonymous_detail.json()["messages"][0]["body"] is None
    assert anonymous_detail.json()["capabilities"]["can_reply"] is False

    blocked_reply = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/messages",
        headers=authorization(reporter.username),
        json={
            "body": "隐藏期间不应继续写入。",
            "client_message_id": str(uuid4()),
        },
    )
    assert blocked_reply.status_code == 409

    restored = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/unhide",
        headers=authorization(admin.username),
    )
    assert restored.status_code == 200
    assert restored.json()["is_hidden"] is False
    assert restored.json()["title"] == "标题中包含不适合公开展示的内容"

    repeated_unhide = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}/unhide",
        headers=authorization(admin.username),
    )
    assert repeated_unhide.status_code == 200
    assert repeated_unhide.json()["is_hidden"] is False

    restored_public = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_id}"
    )
    assert restored_public.json()["title"] == "标题中包含不适合公开展示的内容"
    assert restored_public.json()["messages"][0]["body"] == (
        "隐藏整个 Issue 时，这段正文也不能继续公开。"
    )
    events = list(
        (
            await db_session.execute(
                select(PluginIssueModerationEvent)
                .where(PluginIssueModerationEvent.issue_id == issue_id)
                .order_by(PluginIssueModerationEvent.id)
            )
        ).scalars()
    )
    assert [event.action for event in events] == [
        ModerationAction.HIDE,
        ModerationAction.UNHIDE,
    ]
    assert events[0].reason == "标题包含不适合公开展示的内容"
    assert all(event.actor_id == admin.id for event in events)


async def test_issue_creation_replay_is_idempotent_but_rejects_payload_change(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "create_replay_author",
        "create-replay-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "create_replay_reporter",
        "create-replay-reporter@example.com",
    )
    plugin = await make_plugin(author=plugin_author, slug="create_replay_plugin")
    client_request_id = str(uuid4())
    request = {
        "title": "重复提交不应创建两个 Issue",
        "body": "第一次响应可能在网络中丢失。",
        "client_request_id": client_request_id,
    }

    first = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json=request,
    )
    replay = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json=request,
    )

    assert first.status_code == 201
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["message_count"] == 1

    changed = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={**request, "title": "同一个键不能换标题"},
    )
    assert changed.status_code == 409

    listed = await client.get(f"/api/v1/plugins/{plugin.id}/issues")
    assert [item["id"] for item in listed.json()["items"]] == [first.json()["id"]]


async def test_issue_and_message_cursors_keep_replies_accessible(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "cursor_plugin_author",
        "cursor-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "cursor_reporter",
        "cursor-reporter@example.com",
    )
    plugin = await make_plugin(author=plugin_author, slug="cursor_plugin")

    issue_ids: list[int] = []
    for number in range(2):
        created = await client.post(
            f"/api/v1/plugins/{plugin.id}/issues",
            headers=authorization(reporter.username),
            json={
                "title": f"分页问题 {number}",
                "body": f"分页问题正文 {number}",
                "client_request_id": str(uuid4()),
            },
        )
        assert created.status_code == 201
        issue_ids.append(created.json()["id"])

    first_page = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues?limit=1"
    )
    assert first_page.status_code == 200
    assert [item["id"] for item in first_page.json()["items"]] == [issue_ids[1]]
    assert first_page.json()["next_cursor"] == issue_ids[1]

    second_page = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues",
        params={"limit": 1, "before_id": first_page.json()["next_cursor"]},
    )
    assert [item["id"] for item in second_page.json()["items"]] == [issue_ids[0]]
    assert second_page.json()["next_cursor"] is None

    detail = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_ids[0]}"
    )
    first_message = detail.json()["messages"][0]
    for body, reply_to_id in (
        ("第二条留言", None),
        ("第三条留言引用第一条", first_message["id"]),
    ):
        reply = await client.post(
            f"/api/v1/plugins/{plugin.id}/issues/{issue_ids[0]}/messages",
            headers=authorization(plugin_author.username),
            json={
                "body": body,
                "reply_to_id": reply_to_id,
                "client_message_id": str(uuid4()),
            },
        )
        assert reply.status_code == 201

    message_page = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_ids[0]}/messages",
        params={"limit": 2},
    )
    assert message_page.status_code == 200
    assert len(message_page.json()["items"]) == 2
    assert message_page.json()["next_cursor"] == message_page.json()["items"][-1]["id"]

    final_page = await client.get(
        f"/api/v1/plugins/{plugin.id}/issues/{issue_ids[0]}/messages",
        params={"limit": 2, "after_id": message_page.json()["next_cursor"]},
    )
    assert final_page.status_code == 200
    assert [item["body"] for item in final_page.json()["items"]] == [
        "第三条留言引用第一条"
    ]
    assert final_page.json()["items"][0]["reply_to"]["id"] == first_message["id"]
    assert final_page.json()["items"][0]["reply_to"]["body"] == "分页问题正文 0"
    assert final_page.json()["next_cursor"] is None


async def test_deleting_plugin_removes_its_issue_conversation(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session,
        "delete_issue_plugin_author",
        "delete-issue-plugin-author@example.com",
    )
    reporter = await create_test_user(
        db_session,
        "delete_issue_reporter",
        "delete-issue-reporter@example.com",
    )
    plugin = await make_plugin(author=plugin_author, slug="delete_issue_plugin")
    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/issues",
        headers=authorization(reporter.username),
        json={
            "title": "插件删除时不留下孤儿会话",
            "body": "这条会话应和插件一起清理。",
            "client_request_id": str(uuid4()),
        },
    )
    assert created.status_code == 201

    await PluginService.delete_plugin(db_session, plugin)

    assert await db_session.scalar(select(func.count()).select_from(PluginIssue)) == 0
    assert await db_session.scalar(select(func.count()).select_from(Conversation)) == 0


@pytest.mark.skipif(
    not os.environ.get("MARKET_TEST_DATABASE_URL"),
    reason="requires the isolated PostgreSQL test database",
)
async def test_postgresql_concurrent_replays_have_one_issue_and_one_reply(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "pg_issue_author",
        "pg-issue-author@example.com",
    )
    plugin = await make_plugin(author=author, slug="pg_issue_plugin")
    database_url = os.environ["MARKET_TEST_DATABASE_URL"]
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    issue_key = uuid4()

    async def create_once():
        async with session_factory() as session:
            session_author = await session.get(User, author.id)
            session_plugin = await session.get(Plugin, plugin.id)
            assert session_author is not None
            assert session_plugin is not None
            return await plugin_issue_service.create_issue(
                session,
                plugin=session_plugin,
                actor=session_author,
                title="并发重放只创建一个 Issue",
                body="两个请求使用相同的客户端请求键。",
                client_request_id=issue_key,
            )

    first_issue, second_issue = await asyncio.gather(create_once(), create_once())
    assert first_issue.id == second_issue.id

    message_key = uuid4()

    async def reply_once():
        async with session_factory() as session:
            session_author = await session.get(User, author.id)
            session_plugin = await session.get(Plugin, plugin.id)
            assert session_author is not None
            assert session_plugin is not None
            return await plugin_issue_service.add_message(
                session,
                plugin=session_plugin,
                issue_id=first_issue.id,
                actor=session_author,
                body="并发重放只保存一条回复。",
                reply_to_id=first_issue.messages[0].id,
                client_message_id=message_key,
            )

    first_reply, second_reply = await asyncio.gather(reply_once(), reply_once())
    assert first_reply.id == second_reply.id

    async with session_factory() as session:
        issue_count = await session.scalar(select(func.count()).select_from(PluginIssue))
        message_count = await session.scalar(
            select(func.count()).select_from(ConversationMessage)
        )
        conversation = await session.scalar(
            select(Conversation)
            .join(PluginIssue, PluginIssue.conversation_id == Conversation.id)
            .where(PluginIssue.id == first_issue.id)
        )
        assert issue_count == 1
        assert message_count == 2
        assert conversation is not None
        assert conversation.message_count == 2
    await engine.dispose()


@pytest.mark.skipif(
    not os.environ.get("MARKET_TEST_DATABASE_URL"),
    reason="requires the isolated PostgreSQL test database",
)
async def test_postgresql_serializes_reply_against_close(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "pg_issue_race_author",
        "pg-issue-race-author@example.com",
    )
    plugin = await make_plugin(author=author, slug="pg_issue_race_plugin")
    database_url = os.environ["MARKET_TEST_DATABASE_URL"]
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    for round_number in range(5):
        issue = await plugin_issue_service.create_issue(
            db_session,
            plugin=plugin,
            actor=author,
            title=f"PostgreSQL 关闭与回复竞争 {round_number}",
            body="无论谁先获得行锁，最终状态与消息计数都必须一致。",
            client_request_id=uuid4(),
        )

        async def close_once():
            async with session_factory() as session:
                session_actor = await session.get(User, author.id)
                session_plugin = await session.get(Plugin, plugin.id)
                assert session_actor is not None and session_plugin is not None
                return await plugin_issue_service.transition_issue(
                    session,
                    plugin=session_plugin,
                    issue_id=issue.id,
                    actor=session_actor,
                    target_state=PluginIssueState.CLOSED,
                )

        async def reply_once():
            async with session_factory() as session:
                session_actor = await session.get(User, author.id)
                session_plugin = await session.get(Plugin, plugin.id)
                assert session_actor is not None and session_plugin is not None
                return await plugin_issue_service.add_message(
                    session,
                    plugin=session_plugin,
                    issue_id=issue.id,
                    actor=session_actor,
                    body=f"竞争中的回复 {round_number}",
                    reply_to_id=None,
                    client_message_id=uuid4(),
                )

        results = await asyncio.gather(
            close_once(), reply_once(), return_exceptions=True
        )
        unexpected = [
            result
            for result in results
            if isinstance(result, Exception)
            and not isinstance(result, IssueClosedError)
        ]
        assert unexpected == []

        async with session_factory() as verification_session:
            persisted_issue = await verification_session.get(PluginIssue, issue.id)
            assert persisted_issue is not None
            assert persisted_issue.state == PluginIssueState.CLOSED
            row_count = await verification_session.scalar(
                select(func.count())
                .select_from(ConversationMessage)
                .where(
                    ConversationMessage.conversation_id
                    == persisted_issue.conversation_id
                )
            )
            conversation = await verification_session.get(
                Conversation, persisted_issue.conversation_id
            )
            assert conversation is not None
            assert conversation.message_count == row_count
            assert row_count in (1, 2)

    await engine.dispose()


async def test_real_sqlite_serializes_reply_against_close(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'issue-race.db'}"
    engine = create_async_engine(
        database_url,
        poolclass=NullPool,
        connect_args={"timeout": 5},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        await connection.run_sync(Base.metadata.create_all)

    async with session_factory() as session:
        author = await create_test_user(
            session,
            "sqlite_issue_author",
            "sqlite-issue-author@example.com",
        )
        plugin = Plugin(
            name="SQLite Issue Plugin",
            slug="sqlite_issue_plugin",
            author_id=author.id,
            author_name=author.username,
            tags=[],
            status=PluginStatus.APPROVED,
        )
        session.add(plugin)
        await session.commit()
        issue = await plugin_issue_service.create_issue(
            session,
            plugin=plugin,
            actor=author,
            title="关闭与回复竞争",
            body="最终状态不能撕裂。",
            client_request_id=uuid4(),
        )
        author_id = author.id
        plugin_id = plugin.id
        issue_id = issue.id

    async def close_once():
        async with session_factory() as session:
            actor = await session.get(User, author_id)
            plugin = await session.get(Plugin, plugin_id)
            assert actor is not None and plugin is not None
            return await plugin_issue_service.transition_issue(
                session,
                plugin=plugin,
                issue_id=issue_id,
                actor=actor,
                target_state=PluginIssueState.CLOSED,
            )

    async def reply_once():
        async with session_factory() as session:
            actor = await session.get(User, author_id)
            plugin = await session.get(Plugin, plugin_id)
            assert actor is not None and plugin is not None
            return await plugin_issue_service.add_message(
                session,
                plugin=plugin,
                issue_id=issue_id,
                actor=actor,
                body="竞争中的回复。",
                reply_to_id=None,
                client_message_id=uuid4(),
            )

    results = await asyncio.gather(close_once(), reply_once(), return_exceptions=True)
    unexpected = [
        result
        for result in results
        if isinstance(result, Exception) and not isinstance(result, IssueClosedError)
    ]
    assert unexpected == []

    async with session_factory() as session:
        persisted_issue = await session.get(PluginIssue, issue_id)
        assert persisted_issue is not None
        assert persisted_issue.state == PluginIssueState.CLOSED
        row_count = await session.scalar(
            select(func.count())
            .select_from(ConversationMessage)
            .where(ConversationMessage.conversation_id == persisted_issue.conversation_id)
        )
        conversation = await session.get(Conversation, persisted_issue.conversation_id)
        assert conversation is not None
        assert conversation.message_count == row_count
        assert row_count in (1, 2)
    await engine.dispose()
