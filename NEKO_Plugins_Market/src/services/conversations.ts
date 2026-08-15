import { post, request } from "./http/client";

export interface ConversationActor {
  id: number;
  username: string;
  display_name: string | null;
  avatar_url: string | null;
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

export interface ConversationThread {
  messages: ConversationMessage[];
  next_cursor: number | null;
  can_reply: boolean;
  can_moderate: boolean;
}

export interface MessagePayload {
  body: string;
  reply_to_id?: number;
  client_message_id: string;
}

function cursor(afterId?: number) {
  return afterId ? `?after_id=${afterId}` : "";
}

export const submissionConversationsApi = {
  get(submissionId: number, admin: boolean, afterId?: number) {
    const prefix = admin ? "/admin/review" : "/review";
    return request<ConversationThread>(
      `${prefix}/submissions/${submissionId}/conversation${cursor(afterId)}`,
    );
  },
  reply(submissionId: number, admin: boolean, payload: MessagePayload) {
    const prefix = admin ? "/admin/review" : "/review";
    return post<ConversationMessage>(
      `${prefix}/submissions/${submissionId}/conversation/messages`,
      payload,
    );
  },
};

export const pluginCommentsApi = {
  get(pluginId: number, afterId?: number) {
    return request<ConversationThread>(
      `/plugins/${pluginId}/comments${cursor(afterId)}`,
    );
  },
  reply(pluginId: number, payload: MessagePayload) {
    return post<ConversationMessage>(`/plugins/${pluginId}/comments/messages`, payload);
  },
  hide(pluginId: number, messageId: number) {
    return post<ConversationMessage>(
      `/plugins/${pluginId}/comments/messages/${messageId}/hide`,
      {},
    );
  },
  unhide(pluginId: number, messageId: number) {
    return post<ConversationMessage>(
      `/plugins/${pluginId}/comments/messages/${messageId}/unhide`,
    );
  },
};
