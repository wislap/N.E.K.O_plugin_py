import { post, request } from "./http/client";

export interface ConversationActor {
  id: number;
  username: string;
  display_name: string | null;
  avatar_url: string | null;
}

export interface PluginIssueCapabilities {
  can_reply: boolean;
  can_close: boolean;
  can_reopen: boolean;
  can_moderate: boolean;
  can_hide: boolean;
  can_unhide: boolean;
}

export interface ReplyPreview {
  id: number;
  author: ConversationActor;
  body: string | null;
  is_hidden: boolean;
}

export interface ConversationMessage {
  id: number;
  author: ConversationActor;
  reply_to: ReplyPreview | null;
  body: string | null;
  format: "plain";
  is_hidden: boolean;
  created_at: string;
  can_hide: boolean;
  can_unhide: boolean;
}

export interface PluginIssueSummary {
  id: number;
  plugin_id: number;
  title: string | null;
  state: "open" | "closed";
  is_hidden: boolean;
  author: ConversationActor;
  message_count: number;
  last_message_at: string;
  created_at: string;
  updated_at: string;
  capabilities: PluginIssueCapabilities;
}

export interface PluginIssueDetail extends PluginIssueSummary {
  messages: ConversationMessage[];
  next_message_cursor: number | null;
}

export interface PluginIssueList {
  items: PluginIssueSummary[];
  next_cursor: number | null;
  can_create: boolean;
}

export interface ConversationMessageList {
  items: ConversationMessage[];
  next_cursor: number | null;
}

export const pluginIssuesApi = {
  list(pluginId: number, state?: "open" | "closed", beforeId?: number) {
    const query = new URLSearchParams();
    if (state) query.set("state", state);
    if (beforeId) query.set("before_id", String(beforeId));
    const suffix = query.size ? `?${query.toString()}` : "";
    return request<PluginIssueList>(`/plugins/${pluginId}/issues${suffix}`);
  },

  get(pluginId: number, issueId: number) {
    return request<PluginIssueDetail>(`/plugins/${pluginId}/issues/${issueId}`);
  },

  create(pluginId: number, payload: {
    title: string;
    body: string;
    client_request_id: string;
  }) {
    return post<PluginIssueDetail>(`/plugins/${pluginId}/issues`, payload);
  },

  reply(pluginId: number, issueId: number, payload: {
    body: string;
    reply_to_id?: number;
    client_message_id: string;
  }) {
    return post<ConversationMessage>(
      `/plugins/${pluginId}/issues/${issueId}/messages`,
      payload,
    );
  },

  messages(pluginId: number, issueId: number, afterId?: number) {
    const suffix = afterId ? `?after_id=${afterId}` : "";
    return request<ConversationMessageList>(
      `/plugins/${pluginId}/issues/${issueId}/messages${suffix}`,
    );
  },

  close(pluginId: number, issueId: number) {
    return post<PluginIssueDetail>(`/plugins/${pluginId}/issues/${issueId}/close`);
  },

  reopen(pluginId: number, issueId: number) {
    return post<PluginIssueDetail>(`/plugins/${pluginId}/issues/${issueId}/reopen`);
  },

  hideIssue(pluginId: number, issueId: number) {
    return post<PluginIssueDetail>(`/plugins/${pluginId}/issues/${issueId}/hide`, {});
  },

  unhideIssue(pluginId: number, issueId: number) {
    return post<PluginIssueDetail>(`/plugins/${pluginId}/issues/${issueId}/unhide`);
  },

  hide(pluginId: number, issueId: number, messageId: number) {
    return post<ConversationMessage>(
      `/plugins/${pluginId}/issues/${issueId}/messages/${messageId}/hide`,
      {},
    );
  },

  unhide(pluginId: number, issueId: number, messageId: number) {
    return post<ConversationMessage>(
      `/plugins/${pluginId}/issues/${issueId}/messages/${messageId}/unhide`,
    );
  },
};
