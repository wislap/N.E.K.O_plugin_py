import type { MarketStats } from "./types";
import { request } from "./http/client";

interface MarketStatsResponse {
  total_plugins: number;
  total_downloads: number;
  active_developers: number;
  new_plugins_this_week: number;
}

export const marketApi = {
  async getStats(): Promise<MarketStats> {
    const data = await request<MarketStatsResponse>("/plugins/stats");

    return {
      totalPlugins: data.total_plugins,
      totalDownloads: data.total_downloads,
      activeDevelopers: data.active_developers,
      newPluginsThisWeek: data.new_plugins_this_week,
    };
  }
};
