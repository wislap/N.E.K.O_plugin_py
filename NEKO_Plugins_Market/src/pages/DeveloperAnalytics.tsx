import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from "recharts";
import { AlertTriangle, RefreshCw, TrendingUp } from "lucide-react";

import { Button } from "@/components/ui/button";
import { copy } from "@/i18n";
import { getErrorMessage, reportError } from "@/lib/error-reporting";
import { request } from "@/services/http/client";

type Period = "7d" | "30d" | "90d";

interface TrendData {
  date: string;
  views: number;
  downloads: number;
  comments: number;
  issues: number;
}

interface PluginSummary {
  plugin_id: number;
  plugin_name: string;
  plugin_slug: string;
  views: number;
  downloads: number;
  comments: number;
  issues: number;
  conversion_rate: number;
}

interface TrendResponse {
  period: Period;
  plugin_id: number | null;
  trends: TrendData[];
}

interface SummaryResponse {
  period: Period;
  by_plugin: PluginSummary[];
}

export function DeveloperAnalytics() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [period, setPeriod] = useState<Period>(
    (searchParams.get("period") as Period) || "7d"
  );
  const [trendData, setTrendData] = useState<TrendData[]>([]);
  const [summaryData, setSummaryData] = useState<PluginSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");

  const loadAnalytics = useCallback(async () => {
    try {
      setIsLoading(true);
      setErrorMessage("");

      const [trendRes, summaryRes] = await Promise.all([
        request<TrendResponse>(`/me/developer-dashboard/analytics/trend?period=${period}`),
        request<SummaryResponse>(`/me/developer-dashboard/analytics/summary?period=30d`),
      ]);

      setTrendData(trendRes.trends);
      setSummaryData(summaryRes.by_plugin);
    } catch (error) {
      const message = getErrorMessage(error, "Failed to load analytics");
      setErrorMessage(message);
      reportError(error, {
        title: "Analytics load failed",
        context: { module: "developerAnalytics", action: "load" },
      });
    } finally {
      setIsLoading(false);
    }
  }, [period]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadAnalytics(), 0);
    return () => window.clearTimeout(timer);
  }, [loadAnalytics]);

  const handlePeriodChange = (newPeriod: Period) => {
    setPeriod(newPeriod);
    setSearchParams({ period: newPeriod });
  };

  if (isLoading) {
    return (
      <div className="mx-auto max-w-6xl space-y-6">
        <div className="h-80 animate-pulse rounded-xl border border-border bg-card" />
        <div className="h-64 animate-pulse rounded-xl border border-border bg-card" />
      </div>
    );
  }

  if (errorMessage) {
    return (
      <section className="mx-auto max-w-6xl rounded-xl border border-destructive/30 bg-destructive/10 p-6 text-center">
        <AlertTriangle className="mx-auto h-8 w-8 text-destructive" />
        <p className="mt-3 text-sm text-muted-foreground">{errorMessage}</p>
        <Button
          type="button"
          variant="outline"
          className="mt-4"
          onClick={() => void loadAnalytics()}
        >
          <RefreshCw className="mr-2 h-4 w-4" />
          {copy("common:developerDashboard.retry")}
        </Button>
      </section>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      {/* Period Selector */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold">{copy("common:developerDashboard.analyticsTitle")}</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {copy("common:developerDashboard.analyticsDescription")}
          </p>
        </div>
        <div className="flex gap-2">
          {(["7d", "30d", "90d"] as Period[]).map((p) => (
            <Button
              key={p}
              variant={period === p ? "default" : "outline"}
              size="sm"
              onClick={() => handlePeriodChange(p)}
            >
              {p === "7d" && copy("common:developerDashboard.period7D")}
              {p === "30d" && copy("common:developerDashboard.period30D")}
              {p === "90d" && copy("common:developerDashboard.period90D")}
            </Button>
          ))}
        </div>
      </div>

      {/* Trend Chart */}
      <section className="rounded-xl border border-border bg-card p-6">
        <h2 className="mb-4 font-semibold">{copy("common:developerDashboard.trendChartTitle")}</h2>
        {trendData.length === 0 ? (
          <div className="py-12 text-center text-sm text-muted-foreground">
            {copy("common:developerDashboard.noTrendData")}
          </div>
        ) : (
          <ResponsiveContainer width="100%" height={320}>
            <LineChart data={trendData}>
              <CartesianGrid strokeDasharray="3 3" className="stroke-muted" />
              <XAxis
                dataKey="date"
                className="text-xs"
                tickFormatter={(date) => {
                  const d = new Date(date);
                  return `${d.getMonth() + 1}/${d.getDate()}`;
                }}
              />
              <YAxis className="text-xs" />
              <Tooltip
                contentStyle={{
                  backgroundColor: "hsl(var(--card))",
                  border: "1px solid hsl(var(--border))",
                  borderRadius: "8px",
                }}
              />
              <Legend />
              <Line
                type="monotone"
                dataKey="views"
                stroke="#3b82f6"
                name={copy("common:developerDashboard.views")}
                strokeWidth={2}
              />
              <Line
                type="monotone"
                dataKey="downloads"
                stroke="#10b981"
                name={copy("common:developerDashboard.downloads")}
                strokeWidth={2}
              />
              <Line
                type="monotone"
                dataKey="comments"
                stroke="#a855f7"
                name={copy("common:developerDashboard.comments")}
                strokeWidth={2}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </section>

      {/* Plugin Summary Table */}
      <section className="rounded-xl border border-border bg-card p-6">
        <div className="mb-4 flex items-center gap-2">
          <TrendingUp className="h-5 w-5 text-primary" />
          <h2 className="font-semibold">{copy("common:developerDashboard.pluginSummaryTitle")}</h2>
        </div>
        {summaryData.length === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            {copy("common:developerDashboard.noPluginData")}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-border">
                <tr className="text-left text-muted-foreground">
                  <th className="pb-3 font-medium">{copy("common:developerDashboard.pluginName")}</th>
                  <th className="pb-3 font-medium text-right">{copy("common:developerDashboard.views")}</th>
                  <th className="pb-3 font-medium text-right">{copy("common:developerDashboard.downloads")}</th>
                  <th className="pb-3 font-medium text-right">{copy("common:developerDashboard.conversionRate")}</th>
                  <th className="pb-3 font-medium text-right">{copy("common:developerDashboard.comments")}</th>
                  <th className="pb-3 font-medium text-right">{copy("common:developerDashboard.issues")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {summaryData.map((plugin) => (
                  <tr key={plugin.plugin_id} className="hover:bg-muted/50">
                    <td className="py-3 font-medium">{plugin.plugin_name}</td>
                    <td className="py-3 text-right tabular-nums">{plugin.views.toLocaleString()}</td>
                    <td className="py-3 text-right tabular-nums">{plugin.downloads.toLocaleString()}</td>
                    <td className="py-3 text-right tabular-nums">{plugin.conversion_rate}%</td>
                    <td className="py-3 text-right tabular-nums">{plugin.comments}</td>
                    <td className="py-3 text-right tabular-nums">{plugin.issues}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
