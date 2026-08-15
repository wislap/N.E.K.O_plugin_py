import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { ArrowLeft, Eye, EyeOff, Lock, MessageSquare, Plus, RotateCcw } from "lucide-react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { copy } from "@/i18n";
import { getErrorMessage, reportError } from "@/lib/error-reporting";
import { formatDate } from "@/lib/utils";
import { authRoute, currentMarketPath } from "@/services/oauth";
import {
  pluginIssuesApi,
  type ConversationMessage,
  type PluginIssueDetail,
  type PluginIssueSummary,
} from "@/services/pluginIssues";


type IssueFilter = "open" | "closed" | "all";

function actorName(actor: { display_name: string | null; username: string }) {
  return actor.display_name?.trim() || actor.username;
}

function requestId() {
  return crypto.randomUUID();
}

interface PendingRequest {
  fingerprint: string;
  id: string;
}

function idempotencyKey(ref: MutableRefObject<PendingRequest | null>, fingerprint: string) {
  if (ref.current?.fingerprint !== fingerprint) {
    ref.current = { fingerprint, id: requestId() };
  }
  return ref.current.id;
}

export function PluginIssuesPanel({ pluginId }: { pluginId: number }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const [filter, setFilter] = useState<IssueFilter>("open");
  const [issues, setIssues] = useState<PluginIssueSummary[]>([]);
  const [canCreate, setCanCreate] = useState(false);
  const [nextIssueCursor, setNextIssueCursor] = useState<number | null>(null);
  const [selected, setSelected] = useState<PluginIssueDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [replyBody, setReplyBody] = useState("");
  const [replyTo, setReplyTo] = useState<ConversationMessage | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const createRequest = useRef<PendingRequest | null>(null);
  const replyRequest = useRef<PendingRequest | null>(null);
  const listRequest = useRef(0);
  const detailRequest = useRef(0);
  const mutationRequest = useRef(0);
  const signedIn = Boolean(localStorage.getItem("token"));

  const openIssue = useCallback(async (issueId: number, updateUrl = true) => {
    const request = ++detailRequest.current;
    mutationRequest.current += 1;
    setSubmitting(false);
    setReplyBody("");
    setReplyTo(null);
    setLoading(true);
    setError("");
    try {
      const detail = await pluginIssuesApi.get(pluginId, issueId);
      if (request !== detailRequest.current) return;
      setSelected(detail);
      if (updateUrl) {
        const next = new URLSearchParams(searchParams);
        next.set("tab", "issues");
        next.set("issue", String(issueId));
        setSearchParams(next, { replace: true });
      }
    } catch (caught) {
      if (request !== detailRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.loadFailed")));
      reportError(caught, {
        title: copy("catalog:auto.pluginIssues.loadFailed"),
        context: { module: "pluginIssues", action: "detail", pluginId, issueId },
      });
    } finally {
      if (request === detailRequest.current) {
        setLoading(false);
      }
    }
  }, [pluginId, searchParams, setSearchParams]);

  const loadIssues = useCallback(async () => {
    const request = ++listRequest.current;
    setLoading(true);
    setError("");
    try {
      const result = await pluginIssuesApi.list(
        pluginId,
        filter === "all" ? undefined : filter,
      );
      if (
        request !== listRequest.current
      ) return;
      setIssues(result.items);
      setNextIssueCursor(result.next_cursor);
      setCanCreate(result.can_create);
      const requestedIssue = Number(searchParams.get("issue"));
      if (Number.isInteger(requestedIssue) && requestedIssue > 0) {
        await openIssue(requestedIssue, false);
      }
    } catch (caught) {
      if (request !== listRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.loadFailed")));
    } finally {
      if (request === listRequest.current) {
        setLoading(false);
      }
    }
  }, [filter, openIssue, pluginId, searchParams]);

  useEffect(() => {
    const task = window.setTimeout(() => void loadIssues(), 0);
    return () => window.clearTimeout(task);
  }, [loadIssues]);

  const requireLogin = () => {
    navigate(authRoute("login", currentMarketPath(location)));
  };

  const createIssue = async () => {
    if (!signedIn) {
      requireLogin();
      return;
    }
    if (!title.trim() || !body.trim() || submitting) return;
    const normalizedTitle = title.trim();
    const normalizedBody = body.trim();
    const fingerprint = JSON.stringify([pluginId, normalizedTitle, normalizedBody]);
    const mutation = ++mutationRequest.current;
    setSubmitting(true);
    setError("");
    try {
      const issue = await pluginIssuesApi.create(pluginId, {
        title: normalizedTitle,
        body: normalizedBody,
        client_request_id: idempotencyKey(createRequest, fingerprint),
      });
      if (mutation !== mutationRequest.current) return;
      createRequest.current = null;
      listRequest.current += 1;
      setFilter("open");
      setIssues([issue]);
      setNextIssueCursor(null);
      setTitle("");
      setBody("");
      setShowCreate(false);
      setSelected(issue);
      const next = new URLSearchParams(searchParams);
      next.set("tab", "issues");
      next.set("issue", String(issue.id));
      setSearchParams(next, { replace: true });
    } catch (caught) {
      if (mutation !== mutationRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.createFailed")));
    } finally {
      if (mutation === mutationRequest.current) {
        setSubmitting(false);
      }
    }
  };

  const sendReply = async () => {
    if (!selected || !replyBody.trim() || submitting) return;
    if (!signedIn) {
      requireLogin();
      return;
    }
    const normalizedBody = replyBody.trim();
    const fingerprint = JSON.stringify([selected.id, replyTo?.id ?? null, normalizedBody]);
    const mutation = ++mutationRequest.current;
    const requestedIssueId = selected.id;
    setSubmitting(true);
    setError("");
    try {
      const message = await pluginIssuesApi.reply(pluginId, selected.id, {
        body: normalizedBody,
        reply_to_id: replyTo?.id,
        client_message_id: idempotencyKey(replyRequest, fingerprint),
      });
      if (
        mutation !== mutationRequest.current
        || selected.id !== requestedIssueId
      ) return;
      replyRequest.current = null;
      setSelected((current) => current?.id === requestedIssueId ? {
        ...current,
        messages: [...current.messages.filter((item) => item.id !== message.id), message]
          .sort((left, right) => left.id - right.id),
        message_count: current.message_count + (current.messages.some((item) => item.id === message.id) ? 0 : 1),
        last_message_at: message.created_at,
      } : current);
      setReplyBody("");
      setReplyTo(null);
    } catch (caught) {
      if (mutation !== mutationRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.replyFailed")));
    } finally {
      if (mutation === mutationRequest.current) {
        setSubmitting(false);
      }
    }
  };

  const loadMoreIssues = async () => {
    if (!nextIssueCursor || loading) return;
    const request = ++listRequest.current;
    const requestedCursor = nextIssueCursor;
    setLoading(true);
    setError("");
    try {
      const result = await pluginIssuesApi.list(
        pluginId,
        filter === "all" ? undefined : filter,
        requestedCursor,
      );
      if (
        request !== listRequest.current
      ) return;
      setIssues((current) => [
        ...current,
        ...result.items.filter((item) => !current.some((existing) => existing.id === item.id)),
      ]);
      setNextIssueCursor(result.next_cursor);
    } catch (caught) {
      if (request !== listRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.loadFailed")));
    } finally {
      if (request === listRequest.current) {
        setLoading(false);
      }
    }
  };

  const loadMoreMessages = async () => {
    if (!selected?.next_message_cursor || loading) return;
    const request = ++detailRequest.current;
    const requestedIssueId = selected.id;
    const requestedCursor = selected.next_message_cursor;
    setLoading(true);
    setError("");
    try {
      const result = await pluginIssuesApi.messages(
        pluginId,
        requestedIssueId,
        requestedCursor,
      );
      if (request !== detailRequest.current) return;
      setSelected((current) => current?.id === requestedIssueId ? {
        ...current,
        messages: [
          ...current.messages,
          ...result.items.filter((item) => !current.messages.some((existing) => existing.id === item.id)),
        ].sort((left, right) => left.id - right.id),
        next_message_cursor: result.next_cursor,
      } : current);
    } catch (caught) {
      if (request !== detailRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.loadFailed")));
    } finally {
      if (request === detailRequest.current) {
        setLoading(false);
      }
    }
  };

  const changeState = async (target: "open" | "closed") => {
    if (!selected || submitting) return;
    const mutation = ++mutationRequest.current;
    setSubmitting(true);
    try {
      const issue = target === "open"
        ? await pluginIssuesApi.reopen(pluginId, selected.id)
        : await pluginIssuesApi.close(pluginId, selected.id);
      if (mutation !== mutationRequest.current) return;
      setSelected(issue);
      setIssues((current) => {
        if (filter !== "all" && issue.state !== filter) {
          return current.filter((item) => item.id !== issue.id);
        }
        return current.map((item) => item.id === issue.id ? issue : item);
      });
    } catch (caught) {
      if (mutation !== mutationRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.stateFailed")));
    } finally {
      if (mutation === mutationRequest.current) {
        setSubmitting(false);
      }
    }
  };

  const moderate = async (message: ConversationMessage) => {
    if (!selected || submitting) return;
    const mutation = ++mutationRequest.current;
    const requestedIssueId = selected.id;
    setSubmitting(true);
    try {
      const updated = message.is_hidden
        ? await pluginIssuesApi.unhide(pluginId, selected.id, message.id)
        : await pluginIssuesApi.hide(pluginId, selected.id, message.id);
      if (mutation !== mutationRequest.current) return;
      setSelected((current) => current?.id === requestedIssueId ? {
        ...current,
        messages: current.messages.map((item) => item.id === updated.id ? updated : item),
      } : current);
    } catch (caught) {
      if (mutation !== mutationRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.moderationFailed")));
    } finally {
      if (mutation === mutationRequest.current) {
        setSubmitting(false);
      }
    }
  };

  const moderateIssue = async () => {
    if (!selected || submitting) return;
    const mutation = ++mutationRequest.current;
    const requestedIssueId = selected.id;
    setSubmitting(true);
    try {
      const updated = selected.is_hidden
        ? await pluginIssuesApi.unhideIssue(pluginId, selected.id)
        : await pluginIssuesApi.hideIssue(pluginId, selected.id);
      if (mutation !== mutationRequest.current) return;
      setSelected(updated);
      setIssues((current) => current.map((item) => item.id === requestedIssueId ? updated : item));
    } catch (caught) {
      if (mutation !== mutationRequest.current) return;
      setError(getErrorMessage(caught, copy("catalog:auto.pluginIssues.moderationFailed")));
    } finally {
      if (mutation === mutationRequest.current) {
        setSubmitting(false);
      }
    }
  };

  const backToList = () => {
    detailRequest.current += 1;
    mutationRequest.current += 1;
    setLoading(false);
    setSubmitting(false);
    setSelected(null);
    setReplyBody("");
    setReplyTo(null);
    const next = new URLSearchParams(searchParams);
    next.delete("issue");
    setSearchParams(next, { replace: true });
  };

  if (selected) {
    return (
      <section className="space-y-5" aria-label={copy("catalog:auto.pluginIssues.issueDetail")}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Button variant="ghost" onClick={backToList}>
            <ArrowLeft className="mr-2 h-4 w-4" />
            {copy("catalog:auto.pluginIssues.backToList")}
          </Button>
          <div className="flex gap-2">
            {(selected.capabilities.can_hide || selected.capabilities.can_unhide) && (
              <Button variant="outline" onClick={() => void moderateIssue()} disabled={submitting}>
                {selected.is_hidden ? <Eye className="mr-2 h-4 w-4" /> : <EyeOff className="mr-2 h-4 w-4" />}
                {selected.is_hidden
                  ? copy("catalog:auto.pluginIssues.unhideIssue")
                  : copy("catalog:auto.pluginIssues.hideIssue")}
              </Button>
            )}
            {selected.capabilities.can_close && (
              <Button variant="outline" onClick={() => void changeState("closed")} disabled={submitting}>
                <Lock className="mr-2 h-4 w-4" />
                {copy("catalog:auto.pluginIssues.closeIssue")}
              </Button>
            )}
            {selected.capabilities.can_reopen && (
              <Button variant="outline" onClick={() => void changeState("open")} disabled={submitting}>
                <RotateCcw className="mr-2 h-4 w-4" />
                {copy("catalog:auto.pluginIssues.reopenIssue")}
              </Button>
            )}
          </div>
        </div>

        <div className="rounded-2xl border border-border bg-card p-6 text-card-foreground">
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <Badge variant={selected.state === "open" ? "default" : "secondary"}>
              {selected.state === "open"
                ? copy("catalog:auto.pluginIssues.open")
                : copy("catalog:auto.pluginIssues.closed")}
            </Badge>
            <span className="text-sm text-muted-foreground">#{selected.id}</span>
          </div>
          <h2 className="text-2xl font-semibold">
            {selected.title ?? copy("catalog:auto.pluginIssues.hiddenIssue")}
          </h2>
          <p className="mt-2 text-sm text-muted-foreground">
            {actorName(selected.author)} · {formatDate(selected.created_at)} · {selected.message_count} {copy("catalog:auto.pluginIssues.messages")}
          </p>
        </div>

        <div className="space-y-4">
          {selected.messages.map((message) => (
            <article key={message.id} className="rounded-2xl border border-border bg-card p-5 text-card-foreground">
              <header className="mb-3 flex items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <Avatar className="h-9 w-9">
                    <AvatarImage src={message.author.avatar_url ?? undefined} />
                    <AvatarFallback>{actorName(message.author).slice(0, 1).toUpperCase()}</AvatarFallback>
                  </Avatar>
                  <div>
                    <p className="font-medium">{actorName(message.author)}</p>
                    <p className="text-xs text-muted-foreground">{formatDate(message.created_at)}</p>
                  </div>
                </div>
                <div className="flex gap-2">
                  {selected.capabilities.can_reply && !message.is_hidden && (
                    <Button size="sm" variant="ghost" onClick={() => setReplyTo(message)}>
                      {copy("catalog:auto.pluginIssues.reply")}
                    </Button>
                  )}
                  {(message.can_hide || message.can_unhide) && (
                    <Button size="sm" variant="ghost" onClick={() => void moderate(message)} disabled={submitting}>
                      {message.is_hidden ? <Eye className="mr-1 h-4 w-4" /> : <EyeOff className="mr-1 h-4 w-4" />}
                      {message.is_hidden
                        ? copy("catalog:auto.pluginIssues.unhide")
                        : copy("catalog:auto.pluginIssues.hide")}
                    </Button>
                  )}
                </div>
              </header>
              {message.reply_to && (
                <div className="mb-3 border-l-2 border-primary/50 bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
                  <p className="mb-1 font-medium">
                    {copy("catalog:auto.pluginIssues.replyingTo", { value1: actorName(message.reply_to.author) })}
                  </p>
                  <p className="line-clamp-2">
                    {message.reply_to.body ?? copy("catalog:auto.pluginIssues.hiddenMessage")}
                  </p>
                </div>
              )}
              <p className={message.is_hidden ? "italic text-muted-foreground" : "whitespace-pre-wrap"}>
                {message.body ?? copy("catalog:auto.pluginIssues.hiddenMessage")}
              </p>
            </article>
          ))}
        </div>

        {selected.next_message_cursor && (
          <div className="text-center">
            <Button variant="outline" onClick={() => void loadMoreMessages()} disabled={loading}>
              {copy("catalog:auto.pluginIssues.loadMoreMessages")}
            </Button>
          </div>
        )}

        {selected.capabilities.can_reply ? (
          <div className="rounded-2xl border border-border bg-card p-5">
            {replyTo && (
              <div className="mb-3 flex items-center justify-between rounded-lg bg-muted px-3 py-2 text-sm">
                <span>{copy("catalog:auto.pluginIssues.replyingTo", { value1: actorName(replyTo.author) })}</span>
                <Button size="sm" variant="ghost" onClick={() => setReplyTo(null)}>
                  {copy("catalog:auto.pluginIssues.cancelReply")}
                </Button>
              </div>
            )}
            <label htmlFor="plugin-issue-reply" className="mb-2 block text-sm font-medium">
              {copy("catalog:auto.pluginIssues.replyContent")}
            </label>
            <Textarea
              id="plugin-issue-reply"
              value={replyBody}
              onChange={(event) => setReplyBody(event.target.value)}
              placeholder={copy("catalog:auto.pluginIssues.replyPlaceholder")}
              maxLength={10_000}
              className="min-h-28"
            />
            <Button className="mt-3" onClick={() => void sendReply()} disabled={submitting || !replyBody.trim()}>
              <MessageSquare className="mr-2 h-4 w-4" />
              {copy("catalog:auto.pluginIssues.sendReply")}
            </Button>
          </div>
        ) : selected.is_hidden ? (
          <p className="rounded-xl border border-border bg-muted/30 p-4 text-sm text-muted-foreground">
            {copy("catalog:auto.pluginIssues.hiddenIssueNotice")}
          </p>
        ) : selected.state === "open" && !signedIn ? (
          <Button variant="outline" onClick={requireLogin}>
            {copy("catalog:auto.pluginIssues.loginToReply")}
          </Button>
        ) : selected.state === "open" ? (
          <p className="rounded-xl border border-border bg-muted/30 p-4 text-sm text-muted-foreground">
            {copy("catalog:auto.pluginIssues.writeUnavailable")}
          </p>
        ) : (
          <p className="rounded-xl border border-border bg-muted/30 p-4 text-sm text-muted-foreground">
            {copy("catalog:auto.pluginIssues.closedNotice")}
          </p>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
      </section>
    );
  }

  return (
    <section className="space-y-5" aria-label={copy("catalog:auto.pluginIssues.issueBoard")}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-foreground">{copy("catalog:auto.pluginIssues.issueBoard")}</h2>
          <p className="text-sm text-muted-foreground">{copy("catalog:auto.pluginIssues.description")}</p>
        </div>
        <Button
          onClick={() => canCreate ? setShowCreate((value) => !value) : requireLogin()}
          disabled={signedIn && !canCreate}
          title={signedIn && !canCreate ? copy("catalog:auto.pluginIssues.writeUnavailable") : undefined}
        >
          <Plus className="mr-2 h-4 w-4" />
          {copy("catalog:auto.pluginIssues.newIssue")}
        </Button>
      </div>

      <div className="flex gap-2">
        {(["open", "closed", "all"] as const).map((value) => (
          <Button
            key={value}
            size="sm"
            variant={filter === value ? "default" : "outline"}
            onClick={() => {
              listRequest.current += 1;
              setFilter(value);
            }}
          >
            {value === "open"
              ? copy("catalog:auto.pluginIssues.open")
              : value === "closed"
                ? copy("catalog:auto.pluginIssues.closed")
                : copy("catalog:auto.pluginIssues.all")}
          </Button>
        ))}
      </div>

      {showCreate && (
        <div className="rounded-2xl border border-border bg-card p-5">
          <label htmlFor="plugin-issue-title" className="mb-2 block text-sm font-medium">
            {copy("catalog:auto.pluginIssues.issueTitle")}
          </label>
          <input
            id="plugin-issue-title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            maxLength={200}
            className="mb-4 w-full rounded-md border border-input bg-background px-3 py-2 text-foreground"
          />
          <label htmlFor="plugin-issue-body" className="mb-2 block text-sm font-medium">
            {copy("catalog:auto.pluginIssues.issueDescription")}
          </label>
          <Textarea
            id="plugin-issue-body"
            value={body}
            onChange={(event) => setBody(event.target.value)}
            maxLength={10_000}
            className="min-h-32"
          />
          <div className="mt-3 flex gap-2">
            <Button onClick={() => void createIssue()} disabled={submitting || !title.trim() || !body.trim()}>
              {copy("catalog:auto.pluginIssues.submitIssue")}
            </Button>
            <Button variant="ghost" onClick={() => {
              createRequest.current = null;
              setShowCreate(false);
            }}>
              {copy("catalog:auto.pluginIssues.cancel")}
            </Button>
          </div>
        </div>
      )}

      {loading && <p className="text-sm text-muted-foreground">{copy("catalog:auto.pluginIssues.loading")}</p>}
      {error && <p className="text-sm text-destructive">{error}</p>}
      {!loading && issues.length === 0 && (
        <div className="rounded-2xl border border-dashed border-border p-8 text-center text-muted-foreground">
          {copy("catalog:auto.pluginIssues.empty")}
        </div>
      )}
      <div className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-card">
        {issues.map((issue) => (
          <button
            type="button"
            key={issue.id}
            onClick={() => void openIssue(issue.id)}
            className="flex w-full items-start justify-between gap-4 p-5 text-left transition-colors hover:bg-muted/40"
          >
            <div>
              <div className="mb-1 flex flex-wrap items-center gap-2">
                <Badge variant={issue.state === "open" ? "default" : "secondary"}>
                  {issue.state === "open"
                    ? copy("catalog:auto.pluginIssues.open")
                    : copy("catalog:auto.pluginIssues.closed")}
                </Badge>
                <span className="text-xs text-muted-foreground">#{issue.id}</span>
              </div>
              <h3 className="font-semibold text-foreground">
                {issue.title ?? copy("catalog:auto.pluginIssues.hiddenIssue")}
              </h3>
              <p className="mt-1 text-sm text-muted-foreground">
                {actorName(issue.author)} · {formatDate(issue.last_message_at)}
              </p>
            </div>
            <span className="shrink-0 text-sm text-muted-foreground">
              {issue.message_count} {copy("catalog:auto.pluginIssues.messages")}
            </span>
          </button>
        ))}
      </div>
      {nextIssueCursor && (
        <div className="text-center">
          <Button variant="outline" onClick={() => void loadMoreIssues()} disabled={loading}>
            {copy("catalog:auto.pluginIssues.loadMoreIssues")}
          </Button>
        </div>
      )}
    </section>
  );
}
