import { ExternalLink, FileCheck2, Play, RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewComment, ReviewEvidenceRun, ReviewJob } from "@/services/adminApi";
import { reviewJobAction } from "@/admin/reviewJobPresentation";

function severityClass(severity: ReviewComment["severity"]) {
  if (severity === "critical") return "border-red-500/30 bg-red-500/10 text-red-300";
  if (severity === "major") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  if (severity === "minor") return "border-blue-500/30 bg-blue-500/10 text-blue-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

function statusLabel(status: ReviewEvidenceRun["status"]) {
  if (status === "passed") return "通过";
  if (status === "failed") return "未通过";
  return "运行错误";
}

function statusClass(status: ReviewEvidenceRun["status"]) {
  if (status === "passed") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (status === "failed") return "border-red-500/30 bg-red-500/10 text-red-300";
  return "border-orange-500/30 bg-orange-500/10 text-orange-300";
}

export function ReviewEvidencePanel({
  runs,
  isLoading,
  isError,
  jobs,
  jobsLoading,
  jobsError,
  enqueuePending,
  onEnqueue,
}: {
  runs: ReviewEvidenceRun[];
  isLoading: boolean;
  isError: boolean;
  jobs: ReviewJob[];
  jobsLoading: boolean;
  jobsError: boolean;
  enqueuePending: boolean;
  onEnqueue: () => void;
}) {
  const action = reviewJobAction(jobs);
  const latestJob = jobs[0];
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2 text-base">
            <FileCheck2 className="h-4 w-4" />
            自动审核证据
          </CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">
            {jobsLoading ? "正在读取任务状态…" : jobsError ? "任务状态读取失败" : action.statusLabel}
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={jobsLoading || jobsError || enqueuePending || action.disabled}
          onClick={onEnqueue}
        >
          {enqueuePending || latestJob?.status === "running" ? (
            <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
          ) : (
            <Play className="mr-2 h-4 w-4" />
          )}
          {enqueuePending ? "正在入队" : action.label}
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {isLoading && <Skeleton className="h-20 w-full" />}
        {isError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
            自动审核证据读取失败；这不会改变人工审核状态。
          </div>
        )}
        {jobsError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
            自动审核任务状态读取失败，请先同步页面后再重试。
          </div>
        )}
        {!isLoading && !isError && runs.length === 0 && (
          <div className="rounded-md border border-dashed p-4 text-sm text-muted-foreground">
            当前快照尚无已验证的自动检查报告。人工审核仍可继续。
          </div>
        )}
        {latestJob?.status === "failed" && latestJob.failure_message && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
            {latestJob.failure_message}
          </div>
        )}
        {runs.map((run) => (
          <div key={run.id} className="space-y-3 rounded-md border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-medium">
                  {run.source === "deterministic" ? "确定性检查" : "AI 辅助评审"}
                </div>
                <div className="text-xs text-muted-foreground">
                  {run.provider} · {run.config_version} · {new Date(run.completed_at).toLocaleString()}
                </div>
              </div>
              <Badge variant="outline" className={statusClass(run.status)}>
                {statusLabel(run.status)}
              </Badge>
            </div>
            {run.findings.length > 0 && (
              <div className="space-y-2">
                {run.findings.map((finding) => (
                  <div key={finding.id} className="rounded bg-muted/40 p-2 text-sm">
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <Badge variant="outline" className={severityClass(finding.severity)}>
                        {finding.severity}
                      </Badge>
                      <span>{finding.tool}{finding.rule_id ? `/${finding.rule_id}` : ""}</span>
                      {finding.target_path && (
                        <span className="font-mono">
                          {finding.target_path}{finding.start_line ? `:${finding.start_line}` : ""}
                        </span>
                      )}
                    </div>
                    <p className="mt-2 whitespace-pre-wrap">{finding.message}</p>
                  </div>
                ))}
              </div>
            )}
            {run.details_url && (
              <Button asChild variant="outline" size="sm">
                <a href={run.details_url} target="_blank" rel="noreferrer">
                  <ExternalLink className="mr-2 h-4 w-4" />
                  查看运行详情
                </a>
              </Button>
            )}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
