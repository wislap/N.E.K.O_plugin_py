import { useCallback, useEffect, useRef, useState } from "react";

import { ConversationThread } from "@/components/conversations/ConversationThread";
import { getErrorMessage } from "@/lib/error-reporting";
import type {
  ConversationMessage,
  ConversationThread as ConversationThreadData,
} from "@/services/conversations";


interface ConversationPanelProps {
  title?: string;
  description?: string;
  signedIn: boolean;
  load: (afterId?: number) => Promise<ConversationThreadData>;
  send: (
    body: string,
    replyToId: number | undefined,
    clientMessageId: string,
  ) => Promise<ConversationMessage>;
  moderate?: (message: ConversationMessage) => Promise<ConversationMessage>;
  onLogin?: () => void;
  loadErrorText: string;
  sendErrorText: string;
  moderationErrorText?: string;
  emptyText?: string;
  readOnlyText?: string;
}

interface PendingMessage {
  fingerprint: string;
  id: string;
}

export function ConversationPanel({
  title,
  description,
  signedIn,
  load,
  send,
  moderate,
  onLogin,
  loadErrorText,
  sendErrorText,
  moderationErrorText,
  emptyText,
  readOnlyText,
}: ConversationPanelProps) {
  const [thread, setThread] = useState<ConversationThreadData | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestVersion = useRef(0);
  const pendingMessage = useRef<PendingMessage | null>(null);

  const reload = useCallback(async () => {
    const request = ++requestVersion.current;
    setLoading(true);
    setError("");
    try {
      const result = await load();
      if (request === requestVersion.current) setThread(result);
    } catch (caught) {
      if (request === requestVersion.current) {
        setError(getErrorMessage(caught, loadErrorText));
      }
    } finally {
      if (request === requestVersion.current) setLoading(false);
    }
  }, [load, loadErrorText]);

  useEffect(() => {
    const task = window.setTimeout(() => void reload(), 0);
    return () => {
      window.clearTimeout(task);
      requestVersion.current += 1;
    };
  }, [reload]);

  const submit = async (body: string, replyToId?: number) => {
    const fingerprint = JSON.stringify([replyToId ?? null, body]);
    if (pendingMessage.current?.fingerprint !== fingerprint) {
      pendingMessage.current = { fingerprint, id: crypto.randomUUID() };
    }
    setBusy(true);
    setError("");
    try {
      const message = await send(body, replyToId, pendingMessage.current.id);
      pendingMessage.current = null;
      setThread((current) => current ? {
        ...current,
        messages: [
          ...current.messages.filter((item) => item.id !== message.id),
          message,
        ].sort((left, right) => left.id - right.id),
      } : current);
    } catch (caught) {
      setError(getErrorMessage(caught, sendErrorText));
      throw caught;
    } finally {
      setBusy(false);
    }
  };

  const loadMore = async () => {
    if (!thread?.next_cursor || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await load(thread.next_cursor);
      setThread((current) => current ? {
        ...current,
        messages: [
          ...current.messages,
          ...result.messages.filter(
            (item) => !current.messages.some((existing) => existing.id === item.id),
          ),
        ].sort((left, right) => left.id - right.id),
        next_cursor: result.next_cursor,
      } : current);
    } catch (caught) {
      setError(getErrorMessage(caught, loadErrorText));
    } finally {
      setBusy(false);
    }
  };

  const runModeration = async (message: ConversationMessage) => {
    if (!moderate || busy) return;
    setBusy(true);
    setError("");
    try {
      const updated = await moderate(message);
      setThread((current) => current ? {
        ...current,
        messages: current.messages.map((item) => item.id === updated.id ? updated : item),
      } : current);
    } catch (caught) {
      setError(getErrorMessage(
        caught,
        moderationErrorText ?? sendErrorText,
      ));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-4">
      {(title || description) && (
        <header>
          {title && <h3 className="text-lg font-semibold text-foreground">{title}</h3>}
          {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
        </header>
      )}
      {loading && !thread ? (
        <p className="text-sm text-muted-foreground">…</p>
      ) : thread ? (
        <ConversationThread
          messages={thread.messages}
          canReply={thread.can_reply}
          signedIn={signedIn}
          nextCursor={thread.next_cursor}
          busy={busy}
          emptyText={emptyText}
          readOnlyText={readOnlyText}
          onSend={submit}
          onLoadMore={loadMore}
          onModerate={moderate ? runModeration : undefined}
          onLogin={onLogin}
        />
      ) : null}
      {error && <p className="text-sm text-destructive">{error}</p>}
    </section>
  );
}
