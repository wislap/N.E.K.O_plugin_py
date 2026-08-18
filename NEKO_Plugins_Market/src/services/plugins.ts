import { post, request } from "./http/client";
import { toMarketPlugin } from "./mappers";
import type { PaginatedResponse, Plugin, PluginQuery } from "./types";
import { queryString } from "./utils";

export type RepositoryReadmeResponse = {
  availability: "available" | "missing" | "temporarily_unavailable";
  content: string;
  repository_url: string | null;
  source_ref: string | null;
};

export const pluginsApi = {
  async list(params: PluginQuery = {}, signal?: AbortSignal) {
    const data = await request<PaginatedResponse<Plugin>>(
      `/plugins${queryString(params)}`,
      { signal },
    );
    return {
      ...data,
      items: data.items.map(toMarketPlugin)
    };
  },

  async featured(limit = 6, signal?: AbortSignal) {
    const data = await request<Plugin[]>(`/plugins/featured?limit=${limit}`, { signal });
    return data.map(toMarketPlugin);
  },

  async popular(limit = 6, signal?: AbortSignal) {
    const data = await request<Plugin[]>(`/plugins/popular?limit=${limit}`, { signal });
    return data.map(toMarketPlugin);
  },

  async newest(limit = 6, signal?: AbortSignal) {
    const data = await request<Plugin[]>(`/plugins/newest?limit=${limit}`, { signal });
    return data.map(toMarketPlugin);
  },

  async getById(id: string) {
    const data = await request<Plugin>(`/plugins/${id}`);
    return toMarketPlugin(data);
  },

  async getDetailById(id: string, signal?: AbortSignal) {
    const raw = await request<Plugin>(`/plugins/${id}`, { signal });
    return { raw, plugin: toMarketPlugin(raw) };
  },

  getRepositoryReadme(id: string, signal?: AbortSignal) {
    return request<RepositoryReadmeResponse>(`/plugins/${id}/readme`, { signal });
  },

  mine() {
    return request<Plugin[]>("/plugins/mine");
  },

  recordDownload(pluginId: string) {
    return post<{ message: string; success: boolean }>(`/plugins/${pluginId}/download`);
  },

  setLike(pluginId: string, liked: boolean) {
    return request<{ plugin_id: number; liked: boolean; likes: number }>(
      `/plugins/${pluginId}/like?liked=${liked ? "true" : "false"}`,
      { method: "PUT" }
    );
  }
};
