import type { Plugin } from "../types/index.js";

export interface PluginCardPresentation {
  recommended: boolean;
  version: string | null;
  repositoryUrl: string | null;
  visibleTags: string[];
  hiddenTagCount: number;
}

export function presentPluginCard(plugin: Plugin): PluginCardPresentation {
  const version = plugin.version.trim() || null;
  const repositoryUrl = plugin.githubRepo.trim() || null;
  const visibleTags = plugin.tags.slice(0, 3);

  return {
    recommended: Boolean(plugin.isRecommended),
    version,
    repositoryUrl,
    visibleTags,
    hiddenTagCount: Math.max(0, plugin.tags.length - visibleTags.length),
  };
}
