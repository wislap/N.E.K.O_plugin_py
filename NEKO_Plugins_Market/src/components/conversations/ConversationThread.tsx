import { useId, useState } from "react";
import { Eye, EyeOff, MessageSquare } from "lucide-react";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { copy } from "@/i18n";
import { formatDate } from "@/lib/utils";
import type { ConversationMessage } from "@/services/conversations";


interface ConversationThreadProps {
  messages: ConversationMessage[];
  canReply: boolean;
  signedIn: boolean;
  nextCursor?: number | null;
  busy?: boolean;
  emptyText?: string;
  readOnlyText?: string;
  messageLabel?: string;
  messagePlaceholder?: string;
  sendLabel?: string;
  loginLabel?: string;
  onSend: (body: string, replyToId?: number) => Promise<void>;
  onLoadMore?: () => Promise<void>;
  onModerate?: (message: ConversationMessage) => Promise<void>;
  onLogin?: () => void;
}

function actorName(message: ConversationMessage) {
  return message.author.display_name || message.author.username;
}

export function ConversationThread({
  messages,
  canReply,
  signedIn,
  nextCursor,
  busy = false,
  emptyText,
  readOnlyText,
  messageLabel,
  messagePlaceholder,
  sendLabel,
  loginLabel,
  onSend,
  onLoadMore,
  onModerate,
  onLogin,
}: ConversationThreadProps) {
  const composerId = useId();
  const [body, setBody] = useState("");
  const [replyTo, setReplyTo] = useState<ConversationMessage | null>(null);

  const submit = async () => {
    const normalized = body.trim();
    if (!normalized || busy) return;
    try {
      await onSend(normalized, replyTo?.id);
      setBody("");
      setReplyTo(null);
    } catch {
      // The owning panel renders the localized error and keeps the draft for retry.
    }
  };

  return (
    <div className="min-w-0 space-y-4" aria-label={copy("catalog:auto.conversation.thread")}>
      {messages.length === 0 && (
        <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">
          {emptyText ?? copy("catalog:auto.conversation.empty")}
        </div>
      )}
      {messages.map((message) => (
        <article key={message.id} className="min-w-0 rounded-2xl border border-border bg-card p-5 text-card-foreground">
          <header className="mb-3 flex items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3">
              <Avatar className="h-9 w-9">
                <AvatarImage src={message.author.avatar_url ?? undefined} />
                <AvatarFallback>{actorName(message).slice(0, 1).toUpperCase()}</AvatarFallback>
              </Avatar>
              <div className="min-w-0">
                <p className="truncate font-medium">{actorName(message)}</p>
                <p className="text-xs text-muted-foreground">{formatDate(message.created_at)}</p>
              </div>
            </div>
            <div className="flex gap-2">
              {canReply && !message.is_hidden && (
                <Button size="sm" variant="ghost" onClick={() => setReplyTo(message)}>
                  {copy("catalog:auto.conversation.reply")}
                </Button>
              )}
              {(message.can_hide || message.can_unhide) && onModerate && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => void onModerate(message)}
                >
                  {message.is_hidden ? <Eye className="mr-1 h-4 w-4" /> : <EyeOff className="mr-1 h-4 w-4" />}
                  {message.is_hidden
                    ? copy("catalog:auto.conversation.restore")
                    : copy("catalog:auto.conversation.hide")}
                </Button>
              )}
            </div>
          </header>
          {message.reply_to && (
            <div className="mb-3 border-l-2 border-primary/50 bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
              <p className="mb-1 font-medium">
                {copy("catalog:auto.conversation.replyingTo", {
                  value1: message.reply_to.author.display_name || message.reply_to.author.username,
                })}
              </p>
              <p className="line-clamp-2 break-words [overflow-wrap:anywhere]">
                {message.reply_to.body ?? copy("catalog:auto.conversation.hidden")}
              </p>
            </div>
          )}
          <p className={message.is_hidden ? "break-words italic text-muted-foreground [overflow-wrap:anywhere]" : "whitespace-pre-wrap break-words [overflow-wrap:anywhere]"}>
            {message.body ?? copy("catalog:auto.conversation.hidden")}
          </p>
        </article>
      ))}

      {nextCursor && onLoadMore && (
        <div className="text-center">
          <Button variant="outline" disabled={busy} onClick={() => void onLoadMore()}>
            {copy("catalog:auto.conversation.loadMore")}
          </Button>
        </div>
      )}

      {canReply ? (
        <div className="rounded-2xl border border-border bg-card p-5 text-card-foreground">
          {replyTo && (
            <div className="mb-3 flex min-w-0 items-center justify-between gap-2 rounded-lg bg-muted px-3 py-2 text-sm">
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">{copy("catalog:auto.conversation.replyingTo", { value1: actorName(replyTo) })}</span>
              <Button size="sm" variant="ghost" onClick={() => setReplyTo(null)}>
                {copy("catalog:auto.conversation.cancelReply")}
              </Button>
            </div>
          )}
          <label htmlFor={composerId} className="mb-2 block text-sm font-medium">
            {messageLabel ?? copy("catalog:auto.conversation.message")}
          </label>
          <Textarea
            id={composerId}
            value={body}
            onChange={(event) => setBody(event.target.value)}
            maxLength={10_000}
            placeholder={messagePlaceholder ?? copy("catalog:auto.conversation.placeholder")}
            className="min-h-28"
          />
          <Button className="mt-3" disabled={busy || !body.trim()} onClick={() => void submit()}>
            <MessageSquare className="mr-2 h-4 w-4" />
            {sendLabel ?? copy("catalog:auto.conversation.send")}
          </Button>
        </div>
      ) : !signedIn && onLogin ? (
        <Button variant="outline" onClick={onLogin}>
          {loginLabel ?? copy("catalog:auto.conversation.login")}
        </Button>
      ) : (
        <p className="rounded-xl border border-border bg-muted/30 p-4 text-sm text-muted-foreground">
          {readOnlyText ?? copy("catalog:auto.conversation.readOnly")}
        </p>
      )}
    </div>
  );
}
