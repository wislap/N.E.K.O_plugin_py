from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification
from app.models.plugin_submission import PluginSubmission, SubmissionStatus
from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


def authorization(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def test_review_conversation_is_private_shared_across_both_review_workspaces(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session, "conversation_author", "conversation-author@example.com"
    )
    reviewer = await create_test_user(
        db_session, "conversation_reviewer", "conversation-reviewer@example.com"
    )
    second_reviewer = await create_test_user(
        db_session,
        "conversation_second_reviewer",
        "conversation-second-reviewer@example.com",
    )
    outsider = await create_test_user(
        db_session, "conversation_outsider", "conversation-outsider@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    await grant_permission(db_session, second_reviewer, "plugin:review")
    submission = PluginSubmission(
        author_id=author.id,
        status=SubmissionStatus.IN_REVIEW,
    )
    db_session.add(submission)
    await db_session.commit()
    await db_session.refresh(submission)

    first = await client.post(
        f"/api/v1/review/submissions/{submission.id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "我已经按照检查结果补充了权限说明。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert first.status_code == 201, first.text

    admin_view = await client.get(
        f"/api/v1/admin/review/submissions/{submission.id}/conversation",
        headers=authorization(reviewer.username),
    )
    assert admin_view.status_code == 200
    assert admin_view.json()["messages"][0]["body"] == (
        "我已经按照检查结果补充了权限说明。"
    )
    assert admin_view.json()["can_reply"] is True

    reply = await client.post(
        f"/api/v1/admin/review/submissions/{submission.id}/conversation/messages",
        headers=authorization(reviewer.username),
        json={
            "body": "收到，请再确认 README 中的安装步骤。",
            "reply_to_id": first.json()["id"],
            "client_message_id": str(uuid4()),
        },
    )
    assert reply.status_code == 201
    assert reply.json()["reply_to"]["body"] == "我已经按照检查结果补充了权限说明。"

    reviewer_reply = await client.post(
        f"/api/v1/admin/review/submissions/{submission.id}/conversation/messages",
        headers=authorization(second_reviewer.username),
        json={
            "body": "我补充检查了安装步骤。",
            "reply_to_id": reply.json()["id"],
            "client_message_id": str(uuid4()),
        },
    )
    assert reviewer_reply.status_code == 201
    reviewer_notification_target = await db_session.scalar(
        select(Notification.target_url).where(
            Notification.user_id == reviewer.id,
            Notification.type == "submission_conversation.message",
        )
    )
    assert reviewer_notification_target == (
        f"/admin/review/workspace?submission={submission.id}"
    )

    author_view = await client.get(
        f"/api/v1/review/submissions/{submission.id}/conversation",
        headers=authorization(author.username),
    )
    assert author_view.status_code == 200
    assert [item["body"] for item in author_view.json()["messages"]] == [
        "我已经按照检查结果补充了权限说明。",
        "收到，请再确认 README 中的安装步骤。",
        "我补充检查了安装步骤。",
    ]

    forbidden = await client.get(
        f"/api/v1/review/submissions/{submission.id}/conversation",
        headers=authorization(outsider.username),
    )
    assert forbidden.status_code == 403

    submission.status = SubmissionStatus.CLOSED
    await db_session.commit()
    frozen = await client.get(
        f"/api/v1/review/submissions/{submission.id}/conversation",
        headers=authorization(author.username),
    )
    assert frozen.status_code == 200
    assert frozen.json()["can_reply"] is False

    submission.status = SubmissionStatus.DRAFT
    await db_session.commit()
    draft = await client.get(
        f"/api/v1/review/submissions/{submission.id}/conversation",
        headers=authorization(author.username),
    )
    assert draft.status_code == 200
    assert draft.json()["can_reply"] is False
    rejected_draft_message = await client.post(
        f"/api/v1/review/submissions/{submission.id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "草稿阶段不应该开始审核沟通。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert rejected_draft_message.status_code == 409


async def test_plugin_comments_use_shared_messages_replies_and_admin_hiding(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session, "comment_plugin_author", "comment-plugin-author@example.com"
    )
    commenter = await create_test_user(
        db_session, "comment_writer", "comment-writer@example.com"
    )
    moderator = await create_test_user(
        db_session, "comment_moderator", "comment-moderator@example.com"
    )
    await grant_permission(db_session, moderator, "plugin:manage")
    plugin = await make_plugin(author=plugin_author, slug="comment_surface")

    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/comments/messages",
        headers=authorization(commenter.username),
        json={
            "body": "安装过程很顺利，希望补充快捷键说明。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text

    replied = await client.post(
        f"/api/v1/plugins/{plugin.id}/comments/messages",
        headers=authorization(plugin_author.username),
        json={
            "body": "感谢反馈，下个版本会补充。",
            "reply_to_id": created.json()["id"],
            "client_message_id": str(uuid4()),
        },
    )
    assert replied.status_code == 201
    assert replied.json()["reply_to"]["body"] == "安装过程很顺利，希望补充快捷键说明。"

    public = await client.get(f"/api/v1/plugins/{plugin.id}/comments")
    assert public.status_code == 200
    assert [item["body"] for item in public.json()["messages"]] == [
        "安装过程很顺利，希望补充快捷键说明。",
        "感谢反馈，下个版本会补充。",
    ]

    hidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/comments/messages/{created.json()['id']}/hide",
        headers=authorization(moderator.username),
        json={"reason": "测试隐藏"},
    )
    assert hidden.status_code == 200
    assert hidden.json()["is_hidden"] is True
    assert hidden.json()["body"] == "安装过程很顺利，希望补充快捷键说明。"

    redacted = await client.get(f"/api/v1/plugins/{plugin.id}/comments")
    assert redacted.status_code == 200
    assert redacted.json()["messages"][0]["body"] is None
    assert redacted.json()["messages"][1]["reply_to"]["body"] is None


async def test_legacy_review_api_is_read_only_projection_of_shared_comments(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    plugin_author = await create_test_user(
        db_session, "legacy_api_author", "legacy-api-author@example.com"
    )
    commenter = await create_test_user(
        db_session, "legacy_api_commenter", "legacy-api-commenter@example.com"
    )
    moderator = await create_test_user(
        db_session, "legacy_api_moderator", "legacy-api-moderator@example.com"
    )
    await grant_permission(db_session, moderator, "plugin:manage")
    plugin = await make_plugin(author=plugin_author, slug="legacy-api-comment")

    created = await client.post(
        f"/api/v1/plugins/{plugin.id}/comments/messages",
        headers=authorization(commenter.username),
        json={
            "body": "共享评论正文",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text

    legacy_read = await client.get(f"/api/v1/plugins/{plugin.id}/reviews")
    assert legacy_read.status_code == 200
    assert [item["content"] for item in legacy_read.json()["items"]] == [
        "共享评论正文"
    ]

    hidden = await client.post(
        f"/api/v1/plugins/{plugin.id}/comments/messages/{created.json()['id']}/hide",
        headers=authorization(moderator.username),
        json={"reason": "兼容读取隐藏测试"},
    )
    assert hidden.status_code == 200
    legacy_hidden = await client.get(f"/api/v1/plugins/{plugin.id}/reviews")
    assert legacy_hidden.json()["items"][0]["content"] is None

    retired_create = await client.post(
        f"/api/v1/plugins/{plugin.id}/reviews",
        headers=authorization(commenter.username),
        json={"title": "旧接口标题", "content": "旧接口正文"},
    )
    assert retired_create.status_code == 410

    retired_update = await client.put(
        f"/api/v1/reviews/{created.json()['id']}",
        headers=authorization(commenter.username),
        json={"title": "不能再修改"},
    )
    assert retired_update.status_code == 410

    retired_delete = await client.delete(
        f"/api/v1/reviews/{created.json()['id']}",
        headers=authorization(commenter.username),
    )
    assert retired_delete.status_code == 410
