import { useCallback } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { ConversationPanel } from "@/components/conversations/ConversationPanel";
import { copy } from "@/i18n";
import { authRoute, currentMarketPath } from "@/services/oauth";
import { useCurrentUser } from "@/hooks/use-current-user";
import {
  pluginCommentsApi,
  type ConversationMessage,
} from "@/services/conversations";


export function PluginCommentsPanel({ pluginId }: { pluginId: number }) {
  const navigate = useNavigate();
  const location = useLocation();
  const signedIn = useCurrentUser() !== null;
  const load = useCallback(
    (afterId?: number) => pluginCommentsApi.get(pluginId, afterId),
    [pluginId],
  );
  const send = useCallback(
    (body: string, replyToId: number | undefined, clientMessageId: string) =>
      pluginCommentsApi.reply(pluginId, {
        body,
        reply_to_id: replyToId,
        client_message_id: clientMessageId,
      }),
    [pluginId],
  );
  const moderate = useCallback(
    (message: ConversationMessage) => message.is_hidden
      ? pluginCommentsApi.unhide(pluginId, message.id)
      : pluginCommentsApi.hide(pluginId, message.id),
    [pluginId],
  );

  return (
    <ConversationPanel
      signedIn={signedIn}
      load={load}
      send={send}
      moderate={moderate}
      onLogin={() => navigate(authRoute("login", currentMarketPath(location)))}
      loadErrorText={copy("catalog:auto.pluginComments.loadFailed")}
      sendErrorText={copy("catalog:auto.pluginComments.sendFailed")}
      moderationErrorText={copy("catalog:auto.pluginComments.moderationFailed")}
      emptyText={copy("catalog:auto.pluginComments.empty")}
    />
  );
}
