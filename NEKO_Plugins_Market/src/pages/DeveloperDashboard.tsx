import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Eye,
  MessageSquare,
  Package,
  Plus,
  RefreshCw,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { copy, currentLocale } from "@/i18n";
import { getErrorMessage, reportError } from "@/lib/error-reporting";
import { developerDashboardApi, type DeveloperDashboardData } from "@/services/developerDashboard";
import type { PluginSubmission } from "@/services/submissions";

type DeveloperAction = {
  id: number;
  title: string;
  description: string;
  label: string;
  href: string;
};

function pluginName(submission: PluginSubmission) {
  return submission.current_snapshot?.plugin_name ?? `#${submission.id}`;
}

function actionForSubmission(submission: PluginSubmission): DeveloperAction | null {
  const name = pluginName(submission);
  if (submission.status === "draft") {
    return {
      id: submission.id,
      title: copy("common:developerDashboard.draftTitle", { name }),
      description: copy("common:developerDashboard.draftDescription"),
      label: copy("common:developerDashboard.continueEditing"),
      href: `/developer/submissions?submission=${submission.id}`,
    };
  }
  if (
    submission.review_progress?.next_actor === "author"
    || submission.review_progress?.phase === "author_action"
  ) {
    return {
      id: submission.id,
      title: copy("common:developerDashboard.authorActionTitle", { name }),
      description: copy("common:developerDashboard.authorActionDescription"),
      label: copy("common:developerDashboard.viewFeedback"),
      href: `/developer/submissions?submission=${submission.id}&section=feedback`,
    };
  }
  return null;
}

function formatNumber(value: number) {
  return new Intl.NumberFormat(currentLocale()).format(value);
}

function formatActionCount(total: number, capped: boolean) {
  if (capped && total === 0) {
    return copy("common:developerDashboard.countNeedsReview");
  }
  const value = formatNumber(total);
  return capped
    ? copy("common:developerDashboard.countLowerBound", { value })
    : value;
}

export function DeveloperDashboard() {
  const [data, setData] = useState<DeveloperDashboardData | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");

  const loadDashboard = useCallback(async () => {
    try {
      setIsLoading(true);
      setErrorMessage("");
      setData(await developerDashboardApi.get());
    } catch (error) {
      const message = getErrorMessage(
        error,
        copy("common:diagnostics.developerDashboardLoadFailed"),
      );
      setErrorMessage(message);
      reportError(error, {
        title: copy("common:diagnostics.developerDashboardLoadFailed"),
        context: { module: "developerDashboard", action: "load" },
      });
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadDashboard(), 0);
    return () => window.clearTimeout(timer);
  }, [loadDashboard]);

  const actions = useMemo(
    () => data?.actions
      .map(actionForSubmission)
      .filter((item): item is DeveloperAction => item !== null)
      .slice(0, 3) ?? [],
    [data],
  );

  if (isLoading) {
    return (
      <div className="mx-auto grid max-w-5xl gap-4" aria-label={copy("common:developerDashboard.overview")}>
        <div className="grid gap-3 sm:grid-cols-3">
          {Array.from({ length: 3 }).map((_, index) => (
            <div key={index} className="h-24 animate-pulse rounded-xl border border-border bg-card" />
          ))}
        </div>
        <div className="h-48 animate-pulse rounded-xl border border-border bg-card" />
      </div>
    );
  }

  if (errorMessage || !data) {
    return (
      <section className="mx-auto max-w-5xl rounded-xl border border-destructive/30 bg-destructive/10 p-6 text-center">
        <AlertTriangle className="mx-auto h-8 w-8 text-destructive" />
        <p className="mt-3 text-sm text-muted-foreground">{errorMessage}</p>
        <Button type="button" variant="outline" className="mt-4" onClick={() => void loadDashboard()}>
          <RefreshCw className="mr-2 h-4 w-4" />
          {copy("common:developerDashboard.retry")}
        </Button>
      </section>
    );
  }

  const actionCount = formatActionCount(data.action_total, data.action_total_capped);
  const hasPotentialActions = data.action_total > 0 || data.action_total_capped;

  return (
    <section className="mx-auto max-w-5xl space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-muted-foreground">
          {copy("common:developerDashboard.overviewDescription")}
        </p>
        <Button asChild size="sm" className="sm:hidden">
          <Link to="/upload">
            <Plus className="mr-1.5 h-4 w-4" />
            {copy("common:developerDashboard.submitPlugin")}
          </Link>
        </Button>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        {[
          {
            label: copy("common:developerDashboard.needsAction"),
            value: actionCount,
            icon: AlertTriangle,
            tone: "text-amber-500",
          },
          {
            label: copy("common:developerDashboard.publishedPlugins"),
            value: formatNumber(data.metrics.published_plugins),
            icon: Package,
            tone: "text-emerald-500",
          },
          {
            label: copy("common:developerDashboard.totalDownloads"),
            value: formatNumber(data.metrics.total_downloads),
            icon: Download,
            tone: "text-sky-500",
          },
        ].map((metric) => (
          <article key={metric.label} className="rounded-xl border border-border bg-card p-4">
            <div className="flex items-center justify-between">
              <span className="text-sm text-muted-foreground">{metric.label}</span>
              <metric.icon className={`h-4 w-4 ${metric.tone}`} />
            </div>
            <div className="mt-2 text-2xl font-semibold tabular-nums">{metric.value}</div>
          </article>
        ))}
      </div>

      {/* 本周统计 */}
      <section className="rounded-xl border border-border bg-card p-4 sm:p-5">
        <h2 className="font-semibold">{copy("common:developerDashboard.weekStats")}</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          {copy("common:developerDashboard.weekStatsDescription")}
        </p>
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          {[
            {
              label: copy("common:developerDashboard.weekViews"),
              value: formatNumber(data.metrics.week_views),
              icon: Eye,
              tone: "text-blue-500",
            },
            {
              label: copy("common:developerDashboard.weekDownloads"),
              value: formatNumber(data.metrics.total_downloads),
              icon: Download,
              tone: "text-green-500",
            },
            {
              label: copy("common:developerDashboard.weekComments"),
              value: formatNumber(data.metrics.week_comments),
              icon: MessageSquare,
              tone: "text-purple-500",
            },
          ].map((stat) => (
            <div key={stat.label} className="flex items-center gap-3 rounded-lg border border-border bg-muted/30 p-3">
              <stat.icon className={`h-5 w-5 ${stat.tone}`} />
              <div className="min-w-0">
                <div className="text-sm text-muted-foreground">{stat.label}</div>
                <div className="text-lg font-semibold tabular-nums">{stat.value}</div>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* 插件通知 */}
      {data.plugin_notifications && data.plugin_notifications.length > 0 && (
        <section className="rounded-xl border border-border bg-card p-4 sm:p-5">
          <h2 className="font-semibold">{copy("common:developerDashboard.pluginNotifications")}</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {copy("common:developerDashboard.pluginNotificationsDescription")}
          </p>
          <div className="mt-4 divide-y divide-border rounded-lg border border-border">
            {data.plugin_notifications.map((notification) => (
              <Link
                key={notification.plugin_id}
                to={`/plugins/${notification.plugin_slug}`}
                className="flex items-center justify-between p-4 transition-colors hover:bg-muted/50"
              >
                <div className="min-w-0">
                  <div className="font-medium">{notification.plugin_name}</div>
                  <div className="mt-1 flex gap-3 text-sm text-muted-foreground">
                    {notification.new_comments > 0 && (
                      <span>
                        {copy("common:developerDashboard.newCommentsCount", {
                          count: notification.new_comments,
                        })}
                      </span>
                    )}
                    {notification.new_issues > 0 && (
                      <span>
                        {copy("common:developerDashboard.newIssuesCount", {
                          count: notification.new_issues,
                        })}
                      </span>
                    )}
                  </div>
                </div>
                <Badge variant="secondary">
                  {notification.new_comments + notification.new_issues}
                </Badge>
              </Link>
            ))}
          </div>
        </section>
      )}

      <section className="rounded-xl border border-border bg-card p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold">{copy("common:developerDashboard.attentionTitle")}</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {copy("common:developerDashboard.attentionDescription")}
            </p>
          </div>
          {hasPotentialActions && (
            <div className="flex items-center gap-2">
              <Badge variant="secondary">{actionCount}</Badge>
              {(data.action_total > actions.length || data.action_total_capped) && (
                <Button asChild size="sm" variant="ghost">
                  <Link to="/developer/submissions">
                    {copy("common:developerDashboard.openSubmissions")}
                  </Link>
                </Button>
              )}
            </div>
          )}
        </div>

        {actions.length === 0 && data.action_total_capped ? (
          <div className="mt-4 flex gap-3 rounded-lg border border-amber-500/20 bg-amber-500/10 p-4">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-500" />
            <div>
              <div className="font-medium">{copy("common:developerDashboard.overviewLimitedTitle")}</div>
              <p className="mt-1 text-sm text-muted-foreground">
                {copy("common:developerDashboard.overviewLimitedDescription")}
              </p>
            </div>
          </div>
        ) : actions.length === 0 ? (
          <div className="mt-4 flex gap-3 rounded-lg border border-emerald-500/20 bg-emerald-500/10 p-4">
            <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-500" />
            <div>
              <div className="font-medium">{copy("common:developerDashboard.allClear")}</div>
              <p className="mt-1 text-sm text-muted-foreground">
                {copy("common:developerDashboard.allClearDescription")}
              </p>
            </div>
          </div>
        ) : (
          <div className="mt-4 divide-y divide-border overflow-hidden rounded-lg border border-border">
            {actions.map((action) => (
              <article key={`${action.id}-${action.title}`} className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <h3 className="font-medium">{action.title}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{action.description}</p>
                </div>
                <Button asChild size="sm" variant="outline" className="shrink-0 self-start sm:self-auto">
                  <Link to={action.href}>{action.label}</Link>
                </Button>
              </article>
            ))}
          </div>
        )}
      </section>
    </section>
  );
}
