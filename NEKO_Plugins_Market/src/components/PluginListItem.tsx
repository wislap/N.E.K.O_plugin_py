import { copy } from "../i18n/index.js";
import { useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import { Download, Github, Package, Sparkles, ThumbsUp } from "lucide-react";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import type { Plugin } from "@/types";
import { listItem } from "@/lib/animations";
import { formatNumber, getZoneById } from "@/lib/utils";
import { localizedTag, localizedZone } from "@/i18n/taxonomy";

interface PluginListItemProps {
  plugin: Plugin;
}

const ratingColors: Record<string, string> = {
  S: "#FFD700",
  A: "#C084FC",
  B: "#60A5FA",
  C: "#4ADE80",
  D: "#9CA3AF",
};

export function PluginListItem({ plugin }: PluginListItemProps) {
  const navigate = useNavigate();
  const rawZone = getZoneById(plugin.zone);
  const zone = rawZone ? localizedZone(rawZone) : undefined;
  const zoneColor = zone?.color ?? "#64748B";
  const summaryRating = plugin.adminRating ?? plugin.aiRating ?? null;

  return (
    <motion.article
      variants={listItem}
      whileHover={{ y: -2 }}
      role="link"
      tabIndex={0}
      onClick={() => navigate(`/plugin/${plugin.id}`)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          navigate(`/plugin/${plugin.id}`);
        }
      }}
      className="group cursor-pointer rounded-xl border border-slate-800/70 bg-[#1A1A2E] transition-all duration-300 hover:border-primary/35 hover:bg-[#1d1d34] hover:shadow-[0_0_20px_oklch(var(--primary)/0.1)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
    >
      <div className="flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:gap-5 sm:p-5">
        <div
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border"
          style={{
            backgroundColor: `${zoneColor}18`,
            borderColor: `${zoneColor}55`,
            color: zoneColor,
          }}
        >
          <Package className="h-5 w-5" />
        </div>

        <div className="min-w-0 flex-1">
          <div className="mb-1 flex flex-wrap items-center gap-2">
            {plugin.isRecommended && (
              <Badge className="bg-gradient-to-r from-amber-500 to-orange-500 px-2 py-0.5 text-xs text-white">
                <Sparkles className="mr-1 h-3 w-3" />
                {copy("catalog:auto.pluginCard.recommend")}
              </Badge>
            )}
            <Badge
              className="border px-2 py-0.5 text-xs font-medium"
              style={{
                backgroundColor: `${zoneColor}18`,
                borderColor: `${zoneColor}55`,
                color: zoneColor,
              }}
            >
              {zone?.name}
            </Badge>
          </div>

          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h2 className="truncate text-lg font-semibold text-white transition-colors group-hover:text-primary">
              {plugin.name}
            </h2>
            <div className="flex min-w-0 items-center gap-1.5 text-sm text-slate-400">
              <Avatar className="h-4 w-4">
                <AvatarImage src={plugin.author.avatar} alt={plugin.author.name} />
                <AvatarFallback className="bg-primary text-[10px] text-primary-foreground">
                  {plugin.author.name[0]}
                </AvatarFallback>
              </Avatar>
              <span className="truncate">{plugin.author.name}</span>
            </div>
          </div>

          <p className="mt-1 line-clamp-2 text-sm text-slate-400">{plugin.description}</p>

          {plugin.tags.length > 0 && (
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              {plugin.tags.slice(0, 3).map((tag) => (
                <Badge
                  key={tag}
                  variant="secondary"
                  className="border px-2 py-0.5 text-xs font-medium leading-4"
                  style={{
                    backgroundColor: `${zoneColor}18`,
                    borderColor: `${zoneColor}55`,
                    color: zoneColor,
                  }}
                >
                  {localizedTag(tag)}
                </Badge>
              ))}
              {plugin.tags.length > 3 && (
                <Badge
                  variant="secondary"
                  className="border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-xs font-medium leading-4 text-slate-300"
                >
                  +{plugin.tags.length - 3}
                </Badge>
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-3 border-t border-slate-800/70 pt-3 text-sm sm:max-w-72 sm:justify-end sm:border-l sm:border-t-0 sm:pl-5 sm:pt-0">
          <span className="font-mono text-slate-500">v{plugin.version}</span>
          {summaryRating ? (
            <div className="flex items-center gap-2">
              {[summaryRating.functionality, summaryRating.security, summaryRating.documentation].map((grade, index) => (
                <span
                  key={`${grade}-${index}`}
                  className="flex h-6 w-6 items-center justify-center rounded text-xs font-bold"
                  style={{
                    backgroundColor: `${ratingColors[grade]}20`,
                    color: ratingColors[grade],
                  }}
                >
                  {grade}
                </span>
              ))}
            </div>
          ) : (
            <span className="text-xs text-slate-500">{copy("catalog:auto.pluginCard.toBeRated")}</span>
          )}
          <div className="flex items-center gap-3 text-slate-400">
            <span className="flex items-center gap-1">
              <Download className="h-4 w-4" />
              {formatNumber(plugin.downloads)}
            </span>
            <span className="flex items-center gap-1 text-primary">
              <ThumbsUp className="h-4 w-4" />
              {formatNumber(plugin.likes)}
            </span>
          </div>
          <a
            href={plugin.githubRepo}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(event) => event.stopPropagation()}
            className="text-slate-500 transition-colors hover:text-white"
            aria-label={copy("catalog:auto.pluginCard.storehouse")}
          >
            <Github className="h-4 w-4" />
          </a>
        </div>
      </div>
    </motion.article>
  );
}
