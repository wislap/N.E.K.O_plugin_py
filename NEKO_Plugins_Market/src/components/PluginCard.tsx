import { Link } from "react-router-dom";
import { motion } from "framer-motion";
import { Download, Github, Sparkles, ThumbsUp } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { copy } from "@/i18n";
import { localizedTag, localizedZone } from "@/i18n/taxonomy";
import { listItem } from "@/lib/animations";
import {
  presentPluginCard,
  type PluginRatingGrade,
  type PluginRatingKind,
} from "@/lib/plugin-card-presentation";
import { cn, formatNumber, getZoneById } from "@/lib/utils";
import type { Plugin } from "@/types";

type PluginCardVariant = "grid" | "list";

interface PluginCardProps {
  plugin: Plugin;
  variant?: PluginCardVariant;
}

const ratingColors: Record<PluginRatingGrade, string> = {
  S: "#FFD700",
  A: "#C084FC",
  B: "#60A5FA",
  C: "#4ADE80",
  D: "#9CA3AF",
};

const variantStyles = {
  grid: {
    hoverOffset: -4,
    body: "",
    title: "min-h-14 text-xl",
    description: "line-clamp-3 min-h-[3.75rem]",
    meta: "mt-auto",
    rating: "mt-4",
    footer: "mt-4",
    showRepositoryLabel: true,
  },
  list: {
    hoverOffset: -2,
    body: "sm:grid sm:grid-cols-[minmax(0,1fr)_minmax(18rem,auto)] sm:gap-x-6",
    title: "text-lg sm:min-h-0",
    description: "line-clamp-2 sm:min-h-10",
    meta: "mt-auto sm:mt-0 sm:border-l sm:border-border/70 sm:pl-6",
    rating: "mt-4 sm:mt-0",
    footer: "mt-4 sm:mt-auto",
    showRepositoryLabel: false,
  },
} as const satisfies Record<PluginCardVariant, {
  hoverOffset: number;
  body: string;
  title: string;
  description: string;
  meta: string;
  rating: string;
  footer: string;
  showRepositoryLabel: boolean;
}>;

export function PluginCard({ plugin, variant = "grid" }: PluginCardProps) {
  const rawZone = getZoneById(plugin.zone);
  const zone = rawZone ? localizedZone(rawZone) : undefined;
  const zoneColor = zone?.color ?? "#64748B";
  const presentation = presentPluginCard(plugin);
  const ratingLabels: Record<PluginRatingKind, string> = {
    functionality: copy("catalog:auto.pluginCard.function"),
    security: copy("catalog:auto.pluginCard.safety"),
    documentation: copy("catalog:auto.pluginCard.document"),
  };
  const styles = variantStyles[variant];

  return (
    <motion.div
      variants={listItem}
      whileHover={{ y: styles.hoverOffset }}
      whileTap={{ scale: 0.985 }}
      className="h-full"
    >
      <article className="group relative h-full overflow-hidden rounded-xl border border-border/70 bg-card text-card-foreground transition-all duration-300 hover:border-primary/35 hover:shadow-[0_0_20px_oklch(var(--primary)/0.12)]">
        <Link
          to={`/plugin/${plugin.id}`}
          aria-label={plugin.name}
          className="absolute inset-0 z-0 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-inset"
        />

        <div
          className={cn(
            "pointer-events-none relative z-10 flex h-full flex-col p-5",
            styles.body,
          )}
        >
          <div className="min-w-0">
            <div className="mb-3 flex items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <div className="mb-2 flex min-h-6 flex-wrap items-center gap-2">
                  {presentation.recommended && (
                    <Badge className="bg-gradient-to-r from-amber-500 to-orange-500 px-2 py-0.5 text-xs text-white">
                      <Sparkles className="mr-1 h-3 w-3" />
                      {copy("catalog:auto.pluginCard.recommend")}
                    </Badge>
                  )}
                  <Badge
                    variant="secondary"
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
                <h3
                  className={cn(
                    "line-clamp-2 font-semibold leading-7 transition-colors group-hover:text-primary",
                    styles.title,
                  )}
                >
                  {plugin.name}
                </h3>
              </div>
              <span className="shrink-0 font-mono text-sm text-muted-foreground">
                {presentation.version
                  ? `v${presentation.version}`
                  : copy("catalog:auto.pluginCard.noVersionAvailable")}
              </span>
            </div>

            <div className="mb-4 flex min-w-0 items-center gap-2">
              <Avatar className="h-5 w-5 shrink-0">
                <AvatarImage src={plugin.author.avatar} alt={plugin.author.name} />
                <AvatarFallback className="bg-primary text-xs text-primary-foreground">
                  {plugin.author.name[0]}
                </AvatarFallback>
              </Avatar>
              <span className="truncate text-sm text-muted-foreground">{plugin.author.name}</span>
            </div>

            <p
              className={cn(
                "text-sm leading-5 text-muted-foreground",
                styles.description,
              )}
            >
              {plugin.description}
            </p>

            <div className="mt-4 flex min-h-7 flex-wrap items-center gap-2">
              {presentation.visibleTags.map((tag) => (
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
              {presentation.hiddenTagCount > 0 && (
                <Badge
                  variant="secondary"
                  className="border border-border bg-muted px-2 py-0.5 text-xs font-medium leading-4 text-muted-foreground"
                >
                  +{presentation.hiddenTagCount}
                </Badge>
              )}
            </div>
          </div>

          <div
            className={cn(
              "flex min-w-0 flex-col",
              styles.meta,
            )}
          >
            {presentation.rating ? (
              <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-muted/70 p-2", styles.rating)}>
                {presentation.rating.map(({ kind, grade }) => (
                  <div key={kind} className="flex items-center gap-1.5">
                    <span className="text-xs text-muted-foreground">{ratingLabels[kind]}</span>
                    <span
                      className="flex h-5 w-5 items-center justify-center rounded text-xs font-bold"
                      style={{
                        backgroundColor: `${ratingColors[grade]}20`,
                        color: ratingColors[grade],
                      }}
                    >
                      {grade}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <div className={cn("rounded-lg bg-muted/70 p-2 text-xs text-muted-foreground", styles.rating)}>
                {copy("catalog:auto.pluginCard.toBeRated")}
              </div>
            )}

            <div
              className={cn(
                "flex items-center justify-between border-t border-border/70 pt-3",
                styles.footer,
              )}
            >
              <div className="flex items-center gap-4">
                <span className="flex items-center gap-1 text-muted-foreground">
                  <Download className="h-4 w-4" />
                  <span className="text-sm">{formatNumber(plugin.downloads)}</span>
                </span>
                <span className="flex items-center gap-1 text-primary">
                  <ThumbsUp className="h-4 w-4" />
                  <span className="text-sm">{formatNumber(plugin.likes)}</span>
                </span>
              </div>

              {presentation.repositoryUrl ? (
                <a
                  href={presentation.repositoryUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={copy("catalog:auto.pluginCard.storehouse")}
                  title={copy("catalog:auto.pluginCard.storehouse")}
                  className="pointer-events-auto relative z-20 flex items-center gap-1 text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
                >
                  <Github className="h-4 w-4" />
                  {styles.showRepositoryLabel && (
                    <span className="text-sm">{copy("catalog:auto.pluginCard.storehouse")}</span>
                  )}
                </a>
              ) : (
                <span
                  aria-label={copy("catalog:auto.pluginCard.repositoryUnavailable")}
                  title={copy("catalog:auto.pluginCard.repositoryUnavailable")}
                  className="flex items-center gap-1 text-muted-foreground/60"
                >
                  <Github className="h-4 w-4" />
                  {styles.showRepositoryLabel && (
                    <span className="text-sm">{copy("catalog:auto.pluginCard.repositoryUnavailable")}</span>
                  )}
                </span>
              )}
            </div>
          </div>
        </div>
      </article>
    </motion.div>
  );
}
