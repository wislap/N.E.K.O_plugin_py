import type { Plugin, Rating } from "../types/index.js";

export type PluginRatingKind = "functionality" | "security" | "documentation";
export type PluginRatingGrade = Rating[PluginRatingKind];

export interface PluginCardPresentation {
  recommended: boolean;
  version: string | null;
  repositoryUrl: string | null;
  visibleTags: string[];
  hiddenTagCount: number;
  rating: Array<{ kind: PluginRatingKind; grade: PluginRatingGrade }> | null;
}

export function presentPluginCard(plugin: Plugin): PluginCardPresentation {
  const version = plugin.version.trim() || null;
  const repositoryUrl = plugin.githubRepo.trim() || null;
  const visibleTags = plugin.tags.slice(0, 3);
  const selectedRating = plugin.adminRating ?? plugin.aiRating ?? null;

  return {
    recommended: Boolean(plugin.isRecommended),
    version,
    repositoryUrl,
    visibleTags,
    hiddenTagCount: Math.max(0, plugin.tags.length - visibleTags.length),
    rating: selectedRating
      ? [
          { kind: "functionality", grade: selectedRating.functionality },
          { kind: "security", grade: selectedRating.security },
          { kind: "documentation", grade: selectedRating.documentation },
        ]
      : null,
  };
}
