from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import (
    Conversation,
    ConversationMessage,
    ReviewFindingConversation,
)
from app.models.notification import Notification
from app.models.plugin_submission import (
    PluginSubmission,
    ReviewDecision,
    SubmissionStatus,
)
from tests.conftest import create_test_user, grant_permission
from tests.test_review_workspace import auth, create_submitted_review, login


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


# --- Task 5.12: finding thread stays readable history after the submission is
# --- decided, and a rejected write leaves no trace in any of the three tables.


async def _terminal_readonly_row_counts(db: AsyncSession) -> dict[str, int]:
    """Count the three tables a finding-thread write would touch.

    Counted separately on purpose: the conversation and the link row are created
    lazily on first message, so a read-only check placed *after* the lazy
    creation would leave an empty conversation plus a link row behind while
    still answering 409. Only counting messages would not catch that.
    """
    return {
        "conversation_messages": await db.scalar(
            select(func.count()).select_from(ConversationMessage)
        ),
        "review_finding_conversations": await db.scalar(
            select(func.count()).select_from(ReviewFindingConversation)
        ),
        "conversations": await db.scalar(select(func.count()).select_from(Conversation)),
    }


async def _terminal_readonly_submission_under_review(
    client: AsyncClient,
    *,
    author_username: str,
    reviewer_username: str,
    slug: str,
) -> tuple[int, int]:
    """Drive a submission to IN_REVIEW through the real author/reviewer paths."""
    repo_slug = slug.replace("-", "_")
    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=authorization(author_username),
        json={
            "repo_url": f"https://github.com/wislap/n.e.k.o_plugin_{repo_slug}",
            "plugin_name": "Finding Thread Demo",
            "plugin_slug": repo_slug,
            "description": "A plugin used to exercise finding conversation freezing.",
            "short_description": "Finding thread freeze",
            "zone_slug": "tools",
            "tags": ["工具", "审核"],
            "submitted_ref": "main",
            "resolved_commit": "b" * 40,
            "commit_url": (
                f"https://github.com/wislap/n.e.k.o_plugin_{repo_slug}"
                f"/commit/{'b' * 40}"
            ),
            "license_name": "MIT",
            "metadata": {"plugin_toml_path": "plugin.toml"},
        },
    )
    assert draft.status_code == 201, draft.text
    submission_id = draft.json()["id"]

    submitted = await client.post(
        f"/api/v1/review/submissions/{submission_id}/submit",
        headers=authorization(author_username),
        json={"note": "ready"},
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"

    started = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=authorization(reviewer_username),
        json={"note": "开始人工审核"},
    )
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "in_review"
    return submission_id, started.json()["current_review_case_id"]


async def _terminal_readonly_finding(
    client: AsyncClient, *, case_id: int, reviewer_username: str, body: str
) -> int:
    created = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=authorization(reviewer_username),
        json={
            "severity": "minor",
            "target_area": "code",
            "target_ref": "src/plugin.py:12",
            "body": body,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def test_rejected_submission_freezes_finding_threads_without_any_data_change(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session, "finding_frozen_author", "finding-frozen-author@example.com"
    )
    reviewer = await create_test_user(
        db_session, "finding_frozen_reviewer", "finding-frozen-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, case_id = await _terminal_readonly_submission_under_review(
        client,
        author_username=author.username,
        reviewer_username=reviewer.username,
        slug="finding-frozen",
    )
    discussed_finding_id = await _terminal_readonly_finding(
        client,
        case_id=case_id,
        reviewer_username=reviewer.username,
        body="请补充这个入口的权限说明。",
    )
    untouched_finding_id = await _terminal_readonly_finding(
        client,
        case_id=case_id,
        reviewer_username=reviewer.username,
        body="README 缺少安装步骤。",
    )

    author_first = await client.post(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{discussed_finding_id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "这个入口只在管理员登录后可见，需要写在哪里？",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert author_first.status_code == 201, author_first.text
    reviewer_reply = await client.post(
        f"/api/v1/admin/review/findings/{discussed_finding_id}/conversation/messages",
        headers=authorization(reviewer.username),
        json={
            "body": "写在 README 的权限一节即可。",
            "reply_to_id": author_first.json()["id"],
            "client_message_id": str(uuid4()),
        },
    )
    assert reviewer_reply.status_code == 201, reviewer_reply.text
    author_second = await client.post(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{discussed_finding_id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "好的，我这一稿补上。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert author_second.status_code == 201, author_second.text

    expected_history = [
        "这个入口只在管理员登录后可见，需要写在哪里？",
        "写在 README 的权限一节即可。",
        "好的，我这一稿补上。",
    ]
    before = await _terminal_readonly_row_counts(db_session)

    rejected = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/reject",
        headers=authorization(reviewer.username),
        json={"summary": "仍不符合上架要求"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "closed"
    assert await db_session.scalar(
        select(PluginSubmission.status).where(PluginSubmission.id == submission_id)
    ) is SubmissionStatus.CLOSED

    author_write = await client.post(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{discussed_finding_id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "定案之后还想再补一句。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert author_write.status_code == 409, author_write.text
    reviewer_write = await client.post(
        f"/api/v1/admin/review/findings/{discussed_finding_id}/conversation/messages",
        headers=authorization(reviewer.username),
        json={
            "body": "定案之后审核员也不该再写。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert reviewer_write.status_code == 409, reviewer_write.text

    # The finding that never had a thread is the one that actually pins the
    # ordering: the read-only check must run before ``_finding_link()`` lazily
    # creates the conversation and the link row.
    reviewer_write_untouched = await client.post(
        f"/api/v1/admin/review/findings/{untouched_finding_id}/conversation/messages",
        headers=authorization(reviewer.username),
        json={
            "body": "在从未有过线程的意见上发言。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert reviewer_write_untouched.status_code == 409, reviewer_write_untouched.text
    author_write_untouched = await client.post(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{untouched_finding_id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "作者也在从未有过线程的意见上发言。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert author_write_untouched.status_code == 409, author_write_untouched.text

    after = await _terminal_readonly_row_counts(db_session)
    assert after["conversation_messages"] == before["conversation_messages"]
    assert (
        after["review_finding_conversations"]
        == before["review_finding_conversations"]
    )
    assert after["conversations"] == before["conversations"]

    reviewer_read = await client.get(
        f"/api/v1/admin/review/findings/{discussed_finding_id}/conversation",
        headers=authorization(reviewer.username),
    )
    assert reviewer_read.status_code == 200, reviewer_read.text
    assert [item["body"] for item in reviewer_read.json()["messages"]] == (
        expected_history
    )
    assert reviewer_read.json()["can_reply"] is False

    author_read = await client.get(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{discussed_finding_id}/conversation",
        headers=authorization(author.username),
    )
    assert author_read.status_code == 200, author_read.text
    assert [item["body"] for item in author_read.json()["messages"]] == expected_history
    assert author_read.json()["can_reply"] is False

    untouched_read = await client.get(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{untouched_finding_id}/conversation",
        headers=authorization(author.username),
    )
    assert untouched_read.status_code == 200, untouched_read.text
    assert untouched_read.json()["messages"] == []
    assert untouched_read.json()["can_reply"] is False


async def test_closed_case_freezes_finding_thread_through_the_canceled_decision(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session, "finding_canceled_author", "finding-canceled-author@example.com"
    )
    reviewer = await create_test_user(
        db_session, "finding_canceled_reviewer", "finding-canceled-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, case_id = await _terminal_readonly_submission_under_review(
        client,
        author_username=author.username,
        reviewer_username=reviewer.username,
        slug="finding-canceled",
    )
    finding_id = await _terminal_readonly_finding(
        client,
        case_id=case_id,
        reviewer_username=reviewer.username,
        body="仓库缺少开源许可文件。",
    )
    opening_message = await client.post(
        f"/api/v1/admin/review/findings/{finding_id}/conversation/messages",
        headers=authorization(reviewer.username),
        json={
            "body": "补一个 LICENSE 文件就可以了。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert opening_message.status_code == 201, opening_message.text

    before = await _terminal_readonly_row_counts(db_session)

    closed = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/close",
        headers=authorization(reviewer.username),
        json={"summary": "作者长期无响应，先关闭"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert await db_session.scalar(
        select(PluginSubmission.decision).where(PluginSubmission.id == submission_id)
    ) is ReviewDecision.CANCELED

    author_write = await client.post(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{finding_id}/conversation/messages",
        headers=authorization(author.username),
        json={
            "body": "被关闭之后还想申辩。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert author_write.status_code == 409, author_write.text

    after = await _terminal_readonly_row_counts(db_session)
    assert after["conversation_messages"] == before["conversation_messages"]
    assert (
        after["review_finding_conversations"]
        == before["review_finding_conversations"]
    )
    assert after["conversations"] == before["conversations"]

    author_read = await client.get(
        f"/api/v1/review/submissions/{submission_id}"
        f"/findings/{finding_id}/conversation",
        headers=authorization(author.username),
    )
    assert author_read.status_code == 200, author_read.text
    assert [item["body"] for item in author_read.json()["messages"]] == [
        "补一个 LICENSE 文件就可以了。"
    ]
    assert author_read.json()["can_reply"] is False

    reviewer_read = await client.get(
        f"/api/v1/admin/review/findings/{finding_id}/conversation",
        headers=authorization(reviewer.username),
    )
    assert reviewer_read.status_code == 200, reviewer_read.text
    assert [item["body"] for item in reviewer_read.json()["messages"]] == [
        "补一个 LICENSE 文件就可以了。"
    ]
    assert reviewer_read.json()["can_reply"] is False


REVIEWER_ONLY_BODY = "这条意见线程只对审核员与作者可见 marker-R7f31"
AUTHOR_ONLY_BODY = "作者在这条意见线程里的回应 marker-A2c58"
OTHER_SUBMISSION_BODY = "只属于第二份投稿那条意见的线程内容 marker-B4d72"


async def _open_finding(
    client: AsyncClient,
    *,
    author_token: str,
    reviewer_token: str,
    slug: str,
    body: str = "请补充这一处的权限说明。",
) -> tuple[int, int]:
    """Submit a review, take the case and leave one finding on it.

    Returns ``(submission_id, finding_id)``. The submission stays in
    ``IN_REVIEW`` so the finding thread is writable.
    """
    submitted = await create_submitted_review(client, author_token, slug=slug)
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=auth(reviewer_token),
        json={"note": "Start manual review."},
    )
    assert started.status_code == 200, started.text
    case_id = started.json()["current_review_case_id"]
    finding = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/comments",
        headers=auth(reviewer_token),
        json={
            "severity": "major",
            "target_area": "code",
            "target_ref": "src/plugin.py:12",
            "body": body,
        },
    )
    assert finding.status_code == 201, finding.text
    return submitted["id"], finding.json()["id"]


async def test_finding_conversation_authorization_matrix_over_both_surfaces(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """Reviewer / author / unrelated user x read / write on both surfaces.

    The reviewer surface is permission gated (`plugin:review`), the author
    surface is ownership gated, and neither leaks message content to a subject
    that is refused.

    **Validates: Requirements 1.6**
    """
    author = await create_test_user(
        db_session, "finding_matrix_author", "finding-matrix-author@example.com"
    )
    reviewer = await create_test_user(
        db_session, "finding_matrix_reviewer", "finding-matrix-reviewer@example.com"
    )
    outsider = await create_test_user(
        db_session, "finding_matrix_outsider", "finding-matrix-outsider@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    author_token = await login(client, author.username)
    reviewer_token = await login(client, reviewer.username)
    outsider_token = await login(client, outsider.username)
    submission_id, finding_id = await _open_finding(
        client,
        author_token=author_token,
        reviewer_token=reviewer_token,
        slug="finding-matrix",
    )
    admin_thread = f"/api/v1/admin/review/findings/{finding_id}/conversation"
    author_thread = (
        f"/api/v1/review/submissions/{submission_id}/findings/{finding_id}/conversation"
    )

    def message(body: str) -> dict:
        return {
            "body": body,
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        }

    # Reviewer x write x reviewer surface.
    reviewer_write = await client.post(
        f"{admin_thread}/messages",
        headers=auth(reviewer_token),
        json=message(REVIEWER_ONLY_BODY),
    )
    assert reviewer_write.status_code == 201, reviewer_write.text

    # Reviewer x read x reviewer surface.
    reviewer_read = await client.get(admin_thread, headers=auth(reviewer_token))
    assert reviewer_read.status_code == 200
    assert [item["body"] for item in reviewer_read.json()["messages"]] == [
        REVIEWER_ONLY_BODY
    ]

    # Author x read x author surface.
    author_read = await client.get(author_thread, headers=auth(author_token))
    assert author_read.status_code == 200
    assert [item["body"] for item in author_read.json()["messages"]] == [
        REVIEWER_ONLY_BODY
    ]
    assert author_read.json()["can_reply"] is True

    # Author x write x author surface.
    author_write = await client.post(
        f"{author_thread}/messages",
        headers=auth(author_token),
        json=message(AUTHOR_ONLY_BODY),
    )
    assert author_write.status_code == 201, author_write.text

    # Author x read/write x reviewer surface: no `plugin:review` permission.
    author_on_admin_read = await client.get(admin_thread, headers=auth(author_token))
    assert author_on_admin_read.status_code == 403
    assert REVIEWER_ONLY_BODY not in author_on_admin_read.text
    assert "messages" not in author_on_admin_read.json()
    author_on_admin_write = await client.post(
        f"{admin_thread}/messages",
        headers=auth(author_token),
        json=message("作者不能走审核员端点发消息。"),
    )
    assert author_on_admin_write.status_code == 403
    assert REVIEWER_ONLY_BODY not in author_on_admin_write.text

    # Unrelated user x read/write x reviewer surface.
    outsider_on_admin_read = await client.get(admin_thread, headers=auth(outsider_token))
    assert outsider_on_admin_read.status_code == 403
    assert REVIEWER_ONLY_BODY not in outsider_on_admin_read.text
    assert AUTHOR_ONLY_BODY not in outsider_on_admin_read.text
    assert "messages" not in outsider_on_admin_read.json()
    outsider_on_admin_write = await client.post(
        f"{admin_thread}/messages",
        headers=auth(outsider_token),
        json=message("无关用户不能走审核员端点发消息。"),
    )
    assert outsider_on_admin_write.status_code == 403
    assert REVIEWER_ONLY_BODY not in outsider_on_admin_write.text

    # Unrelated user x read/write x author surface: not the submission author.
    outsider_on_author_read = await client.get(
        author_thread, headers=auth(outsider_token)
    )
    assert outsider_on_author_read.status_code == 403
    assert REVIEWER_ONLY_BODY not in outsider_on_author_read.text
    assert AUTHOR_ONLY_BODY not in outsider_on_author_read.text
    assert "messages" not in outsider_on_author_read.json()
    outsider_on_author_write = await client.post(
        f"{author_thread}/messages",
        headers=auth(outsider_token),
        json=message("无关用户不能走作者端点发消息。"),
    )
    assert outsider_on_author_write.status_code == 403
    assert REVIEWER_ONLY_BODY not in outsider_on_author_write.text

    # Reviewer x read/write x author surface: the author surface is ownership
    # gated, holding `plugin:review` does not substitute for being the author.
    reviewer_on_author_read = await client.get(
        author_thread, headers=auth(reviewer_token)
    )
    assert reviewer_on_author_read.status_code == 403
    assert REVIEWER_ONLY_BODY not in reviewer_on_author_read.text
    assert AUTHOR_ONLY_BODY not in reviewer_on_author_read.text
    reviewer_on_author_write = await client.post(
        f"{author_thread}/messages",
        headers=auth(reviewer_token),
        json=message("审核员要走审核员端点。"),
    )
    assert reviewer_on_author_write.status_code == 403

    # None of the refused writes reached the thread.
    final_thread = await client.get(admin_thread, headers=auth(reviewer_token))
    assert [item["body"] for item in final_thread.json()["messages"]] == [
        REVIEWER_ONLY_BODY,
        AUTHOR_ONLY_BODY,
    ]


async def test_finding_conversation_rejects_cross_submission_pair_without_leaking(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """A mismatched ``(submission_id, finding_id)`` pair is a 404, not a peek.

    Both submissions belong to the same author, so the ownership check passes
    and the pair check is the only thing standing between the request and the
    other submission's thread.

    **Validates: Requirements 1.5**
    """
    author = await create_test_user(
        db_session, "cross_finding_author", "cross-finding-author@example.com"
    )
    reviewer = await create_test_user(
        db_session, "cross_finding_reviewer", "cross-finding-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    author_token = await login(client, author.username)
    reviewer_token = await login(client, reviewer.username)
    first_submission_id, first_finding_id = await _open_finding(
        client,
        author_token=author_token,
        reviewer_token=reviewer_token,
        slug="cross-finding-first",
        body="第一份投稿的审核意见。",
    )
    second_submission_id, second_finding_id = await _open_finding(
        client,
        author_token=author_token,
        reviewer_token=reviewer_token,
        slug="cross-finding-second",
        body="第二份投稿的审核意见。",
    )
    seeded = await client.post(
        f"/api/v1/admin/review/findings/{second_finding_id}/conversation/messages",
        headers=auth(reviewer_token),
        json={
            "body": OTHER_SUBMISSION_BODY,
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert seeded.status_code == 201, seeded.text

    mismatched = (
        f"/api/v1/review/submissions/{first_submission_id}"
        f"/findings/{second_finding_id}/conversation"
    )
    mismatched_read = await client.get(mismatched, headers=auth(author_token))
    assert mismatched_read.status_code == 404
    assert mismatched_read.json()["detail"] == "review finding not found"
    assert OTHER_SUBMISSION_BODY not in mismatched_read.text
    assert "messages" not in mismatched_read.json()

    mismatched_write = await client.post(
        f"{mismatched}/messages",
        headers=auth(author_token),
        json={
            "body": "跨投稿写入也不该落地。",
            "reply_to_id": None,
            "client_message_id": str(uuid4()),
        },
    )
    assert mismatched_write.status_code == 404
    assert mismatched_write.json()["detail"] == "review finding not found"
    assert OTHER_SUBMISSION_BODY not in mismatched_write.text

    reversed_pair = await client.get(
        f"/api/v1/review/submissions/{second_submission_id}"
        f"/findings/{first_finding_id}/conversation",
        headers=auth(author_token),
    )
    assert reversed_pair.status_code == 404
    assert "messages" not in reversed_pair.json()

    # The second submission's thread is untouched and still readable through
    # its own pair.
    intact = await client.get(
        f"/api/v1/review/submissions/{second_submission_id}"
        f"/findings/{second_finding_id}/conversation",
        headers=auth(author_token),
    )
    assert intact.status_code == 200
    assert [item["body"] for item in intact.json()["messages"]] == [
        OTHER_SUBMISSION_BODY
    ]
