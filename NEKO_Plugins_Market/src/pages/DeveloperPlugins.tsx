import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Download, Github, Heart, Package, Plus, RefreshCw, Upload } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { copy, currentLocale } from "@/i18n";
import { getErrorMessage, reportError } from "@/lib/error-reporting";
import { presentVersionVerification } from "@/lib/version-verification-presentation";
import { developerDashboardApi, type DeveloperDashboardPlugin } from "@/services/developerDashboard";
import type { LatestVersion } from "@/services/types";

function formatNumber(value: number) {
  return new Intl.NumberFormat(currentLocale()).format(value);
}

function versionLabel(version: LatestVersion) {
  const verification = presentVersionVerification(
    version.verification_status,
    version.verification_summary,
  );
  const release = copy(
    version.channel === "beta"
      ? "common:developerDashboard.betaVersion"
      : "common:developerDashboard.stableVersion",
    { version: version.version },
  );
  const toneClass = {
    success: "border-emerald-500/30 text-emerald-700 dark:text-emerald-300",
    warning: "border-amber-500/30 text-amber-700 dark:text-amber-300",
    danger: "border-red-500/30 text-red-700 dark:text-red-300",
    neutral: "border-border text-muted-foreground",
  }[verification.tone];
  return {
    label: copy("common:developerDashboard.versionStatus", {
      version: release,
      verification: verification.label,
    }),
    toneClass,
  };
}

export function DeveloperPlugins() {
  const [plugins, setPlugins] = useState<DeveloperDashboardPlugin[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");

  const loadPlugins = useCallback(async () => {
    try {
      setIsLoading(true);
      setErrorMessage("");
      setPlugins(await developerDashboardApi.plugins());
    } catch (error) {
      const message = getErrorMessage(error, copy("common:diagnostics.developerDashboardLoadFailed"));
      setErrorMessage(message);
      reportError(error, {
        title: copy("common:diagnostics.developerDashboardLoadFailed"),
        context: { module: "developerPlugins", action: "load" },
      });
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadPlugins(), 0);
    return () => window.clearTimeout(timer);
  }, [loadPlugins]);

  if (isLoading) {
    return (
      <div className="grid gap-3" aria-label={copy("common:developerDashboard.pluginsNavigation")}>
        {Array.from({ length: 3 }).map((_, index) => (
          <div key={index} className="h-28 animate-pulse rounded-xl border border-border bg-card" />
        ))}
      </div>
    );
  }

  if (errorMessage) {
    return (
      <section className="rounded-xl border border-destructive/30 bg-destructive/10 p-6 text-center">
        <p className="text-sm text-destructive">{errorMessage}</p>
        <Button type="button" variant="outline" className="mt-4" onClick={() => void loadPlugins()}>
          <RefreshCw className="mr-2 h-4 w-4" />
          {copy("common:developerDashboard.retry")}
        </Button>
      </section>
    );
  }

  return (
    <section className="mx-auto max-w-5xl space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-muted-foreground">
          {copy("common:developerDashboard.pluginsPageDescription")}
        </p>
        <Button asChild size="sm" className="sm:hidden">
          <Link to="/upload"><Plus className="mr-1.5 h-4 w-4" />{copy("common:developerDashboard.submitPlugin")}</Link>
        </Button>
      </div>

      {plugins.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border bg-card p-10 text-center">
          <Package className="mx-auto h-10 w-10 text-muted-foreground" />
          <h2 className="mt-3 font-medium">{copy("common:developerDashboard.noPublishedPlugins")}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{copy("common:developerDashboard.noPublishedPluginsDescription")}</p>
        </div>
      ) : (
        <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
          {plugins.map((plugin) => {
            const versions = [plugin.stable_version, plugin.beta_version].filter(
              (version): version is LatestVersion => version !== null,
            );
            const canPublish = plugin.status === "approved";
            return (
              <article key={plugin.id} className="p-4 sm:p-5">
                <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="truncate font-semibold">{plugin.name}</h2>
                      <Badge variant={canPublish ? "default" : "secondary"}>
                        {canPublish ? copy("common:developerDashboard.approved") : copy("common:developerDashboard.disabled")}
                      </Badge>
                      {versions.length === 0 ? (
                        <Badge variant="outline">{copy("common:developerDashboard.noVersion")}</Badge>
                      ) : versions.map((version) => {
                        const presentation = versionLabel(version);
                        return (
                          <Badge
                            key={`${version.channel}-${version.version}`}
                            variant="outline"
                            className={presentation.toneClass}
                          >
                            {presentation.label}
                          </Badge>
                        );
                      })}
                    </div>
                    <div className="mt-2 flex gap-4 text-sm text-muted-foreground">
                      <span className="inline-flex items-center gap-1.5"><Download className="h-4 w-4" />{formatNumber(plugin.download_count)}</span>
                      <span className="inline-flex items-center gap-1.5"><Heart className="h-4 w-4" />{formatNumber(plugin.likes)}</span>
                    </div>
                    {!canPublish && (
                      <p className="mt-2 text-sm text-muted-foreground">{copy("common:developerDashboard.disabledManagementHint")}</p>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {canPublish && (
                      <>
                        <Button asChild size="sm" variant="outline">
                          <Link to={`/plugin/${plugin.id}`}>{copy("common:developerDashboard.openPlugin")}</Link>
                        </Button>
                        <Button asChild size="sm">
                          <Link to={`/plugin/${plugin.id}?tab=versions&action=publish`}>
                            <Upload className="mr-1.5 h-4 w-4" />
                            {copy(versions.length > 0 ? "common:developerDashboard.publishVersion" : "common:developerDashboard.publishFirstVersion")}
                          </Link>
                        </Button>
                      </>
                    )}
                    {plugin.repo_url && (
                      <Button asChild size="icon" variant="ghost">
                        <a href={plugin.repo_url} target="_blank" rel="noopener noreferrer" aria-label={copy("common:developerDashboard.openGithub")}>
                          <Github className="h-4 w-4" />
                        </a>
                      </Button>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
