import { request } from "./http/client";
import type { LatestVersion } from "./types";
import type { PluginSubmission } from "./submissions";

export interface DeveloperDashboardMetrics {
  published_plugins: number;
  total_downloads: number;
  total_likes: number;
  total_views: number;
  week_views: number;
  week_comments: number;
  week_issues: number;
}

export interface PluginNotificationItem {
  plugin_id: number;
  plugin_name: string;
  plugin_slug: string;
  new_comments: number;
  new_issues: number;
}

export interface DeveloperDashboardPlugin {
  id: number;
  name: string;
  slug: string;
  icon_url?: string | null;
  repo_url?: string | null;
  status: "approved" | "disabled" | string;
  download_count: number;
  likes: number;
  stable_version?: LatestVersion | null;
  beta_version?: LatestVersion | null;
}

export interface DeveloperDashboardData {
  metrics: DeveloperDashboardMetrics;
  action_total: number;
  action_total_capped: boolean;
  actions: PluginSubmission[];
  plugin_notifications: PluginNotificationItem[];
}

export const developerDashboardApi = {
  get() {
    return request<DeveloperDashboardData>("/me/developer-dashboard");
  },
  plugins() {
    return request<DeveloperDashboardPlugin[]>("/me/developer-dashboard/plugins");
  },
};
