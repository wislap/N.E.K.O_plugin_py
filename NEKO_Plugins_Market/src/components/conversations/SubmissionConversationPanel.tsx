import { useCallback } from "react";

import { ConversationPanel } from "@/components/conversations/ConversationPanel";
import { copy } from "@/i18n";
import { submissionConversationsApi } from "@/services/conversations";


export function SubmissionConversationPanel({
  submissionId,
  admin,
}: {
  submissionId: number;
  admin: boolean;
}) {
  const load = useCallback(
    (afterId?: number) => submissionConversationsApi.get(submissionId, admin, afterId),
    [admin, submissionId],
  );
  const send = useCallback(
    (body: string, replyToId: number | undefined, clientMessageId: string) =>
      submissionConversationsApi.reply(submissionId, admin, {
        body,
        reply_to_id: replyToId,
        client_message_id: clientMessageId,
      }),
    [admin, submissionId],
  );

  return (
    <ConversationPanel
      title={copy("catalog:auto.reviewConversation.title")}
      description={copy("catalog:auto.reviewConversation.description")}
      signedIn
      load={load}
      send={send}
      loadErrorText={copy("catalog:auto.reviewConversation.loadFailed")}
      sendErrorText={copy("catalog:auto.reviewConversation.sendFailed")}
      emptyText={copy("catalog:auto.reviewConversation.empty")}
      readOnlyText={copy("catalog:auto.reviewConversation.readOnly")}
    />
  );
}
