import { useCallback } from "react";

import { ConversationPanel } from "@/components/conversations/ConversationPanel";
import { copy } from "@/i18n";
import {
  reviewFindingConversationsApi,
  type ReviewFindingAudience,
} from "@/services/conversations";


export interface ReviewFindingThreadPanelProps {
  submissionId: number;
  findingId: number;
  /** 审核员走 admin 端点，作者走带投稿归属校验的端点；端点选择在服务层完成。 */
  audience: ReviewFindingAudience;
  /**
   * 发言成功后的刷新钩子，由接入方各自提供：审核员侧传
   * `useInvalidateReviewFindingThread` 的返回值，作者侧传自己的工作区重载，
   * 这样查询库不会被拖进作者侧组件树。
   */
  onMessageSent?: () => void | Promise<void>;
}

/**
 * 单条审核意见的会话线程。内部复用 `ConversationPanel`，首次加载、翻页、
 * `client_message_id` 幂等与乐观合并都由它承担，这里只做端点绑定、受众文案
 * 与线程区自身的滚动边界。
 */
export function ReviewFindingThreadPanel({
  submissionId,
  findingId,
  audience,
  onMessageSent,
}: ReviewFindingThreadPanelProps) {
  const load = useCallback(
    (afterId?: number) => reviewFindingConversationsApi.get(
      { submissionId, findingId, audience },
      afterId,
    ),
    [audience, findingId, submissionId],
  );

  const send = useCallback(
    async (body: string, replyToId: number | undefined, clientMessageId: string) => {
      const message = await reviewFindingConversationsApi.reply(
        { submissionId, findingId, audience },
        { body, reply_to_id: replyToId, client_message_id: clientMessageId },
      );
      try {
        await onMessageSent?.();
      } catch {
        // 刷新失败不能冒充发送失败：消息已入库且面板已就地合并，
        // 把刷新异常抛回去会让面板显示发送失败文案。计数下次加载自然收敛。
      }
      return message;
    },
    [audience, findingId, onMessageSent, submissionId],
  );

  return (
    <div className="flex min-h-0 flex-col gap-3">
      <p className="text-xs text-muted-foreground">
        {audience === "reviewer"
          ? copy("catalog:auto.reviewFindingConversation.reviewerDescription")
          : copy("catalog:auto.reviewFindingConversation.authorDescription")}
      </p>
      {/*
        Sheet 与作者详情本身已经提供纵向滚动边界。这里不能再给“消息 + 输入框”
        套一层固定高度，否则消息稍多时输入框会被裁在一块空白区域上方。这里只
        负责阻止长 URL / commit 横向撑破面板；key 仍用于切换意见时清理线程状态。
      */}
      <div
        key={`${audience}:${submissionId}:${findingId}`}
        className="min-w-0 overflow-x-hidden overscroll-contain pr-1"
      >
        <ConversationPanel
          signedIn
          load={load}
          send={send}
          loadErrorText={copy("catalog:auto.reviewFindingConversation.loadFailed")}
          sendErrorText={copy("catalog:auto.reviewFindingConversation.sendFailed")}
          emptyText={copy("catalog:auto.reviewFindingConversation.empty")}
          readOnlyText={copy("catalog:auto.reviewFindingConversation.readOnly")}
        />
      </div>
    </div>
  );
}
