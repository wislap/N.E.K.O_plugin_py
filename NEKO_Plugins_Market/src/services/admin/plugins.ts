import {
  del,
  put,
  request
} from "@/services/http/client";
import type { PaginatedResponse, Plugin } from "@/services/types";
import { queryString } from "@/services/utils";

export interface AdminPluginListParams extends Record<string, unknown> {
  q?: string;
  status?: string;
  author?: string;
  sort_by?: "created_at" | "download_count" | "likes" | "name";
  sort_order?: "asc" | "desc";
  featured_only?: boolean;
  page?: number;
  page_size?: number;
}

export interface AdminPluginDetail extends Plugin {
  description?: string | null;
}

export interface AdminPluginUpdatePayload {
  name?: string;
  short_description?: string | null;
  description?: string | null;
  icon_url?: string | null;
  repo_url?: string | null;
  zone_slug?: string | null;
  tags?: string[];
  is_featured?: boolean;
}

export function getAdminPlugins(params: AdminPluginListParams = {}) {
  const query = queryString(params);
  return request<PaginatedResponse<Plugin>>(`/admin/plugins${query}`);
}

export function getAdminPlugin(pluginId: number) {
  return request<AdminPluginDetail>(`/admin/plugins/${pluginId}`);
}

export function updateAdminPlugin(pluginId: number, data: AdminPluginUpdatePayload) {
  return put<AdminPluginDetail>(`/admin/plugins/${pluginId}`, data);
}

export function deleteAdminPlugin(pluginId: number) {
  return del<{ message: string }>(`/admin/plugins/${pluginId}`);
}
