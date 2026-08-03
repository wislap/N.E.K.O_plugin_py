import { ExternalLink, LoaderCircle, Play, RotateCcw, TableProperties } from "lucide-react";
import {
  reviewCheckAction,
  reviewCheckConclusionPresentation,
  reviewCheckExecutionPresentation,
  reviewCheckRetryPresentation
} from "@/admin/reviewCheckPresentation";
import {
  isDegradedPluginVerification,
  presentVerificationCheck,
} from "@/lib/submission-review-presentation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewCheckMatrix } from "@/services/adminApi";

export function ReviewCheckMatrixPanel({
  matrix,
  isLoading,
  isError,
  pendingCheckId,
  onRun
}: {
  matrix?: ReviewCheckMatrix;
  isLoading: boolean;
  isError: boolean;
  pendingCheckId: string | null;
  onRun: (checkId: string) => void;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <TableProperties className="h-4 w-4" />
          审核检查矩阵
        </CardTitle>
        <p className="text-xs text-muted-foreground">
          Market 只读取插件仓库为当前 commit 生成的 GitHub Actions 验证证据；不会拉取仓库或在平台运行 Ruff。
        </p>
      </CardHeader>
      <CardContent className="space-y-3">
        {isLoading && <Skeleton className="h-24 w-full" />}
        {isError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
            检查矩阵读取失败。为避免误发布，当前不能通过。
          </div>
        )}
        {matrix?.checks.map((check) => {
          const action = reviewCheckAction(check.execution_state, check.conclusion);
          const retry = reviewCheckRetryPresentation(check);
          const diagnostic = presentVerificationCheck(check);
          const verificationDegraded = isDegradedPluginVerification(check);
          const execution = verificationDegraded
            ? {
                label: "状态已读取",
                className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
              }
            : reviewCheckExecutionPresentation(check.execution_state);
          const conclusion = verificationDegraded
            ? {
                label: "未自动验证",
                className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
              }
            : reviewCheckConclusionPresentation(check.conclusion);
          const optionalVerification = check.check_id === "plugin.verify";
          const pending = pendingCheckId === check.check_id;
          return (
            <div key={check.check_id} className="grid gap-3 rounded-md border p-3 lg:grid-cols-[minmax(0,1fr)_auto_auto] lg:items-center">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{diagnostic.label}</span>
                  <Badge variant="outline">{check.category}</Badge>
                  {verificationDegraded ? (
                    <Badge variant="outline">已降级人工审核</Badge>
                  ) : optionalVerification ? (
                    <Badge variant="outline">可选增强</Badge>
                  ) : (
                    <>
                      {check.required && <Badge variant="outline">必需</Badge>}
                      {check.blocking && <Badge variant="outline">参与门禁</Badge>}
                    </>
                  )}
                  {check.waivable && <Badge variant="outline">可豁免</Badge>}
                </div>
                <div className="mt-2 text-xs text-muted-foreground">
                  {check.finding_count} 项发现
                  {check.config_version ? ` · ${check.config_version}` : ""}
                  {check.last_checked_at
                    ? ` · 上次读取 ${new Date(check.last_checked_at).toLocaleString()}`
                    : check.completed_at
                      ? ` · 完成 ${new Date(check.completed_at).toLocaleString()}`
                      : ""}
                </div>
                <div className="mt-2 rounded-md border border-slate-500/20 bg-slate-500/5 p-2 text-sm">
                  <div>{diagnostic.summary}</div>
                  <div className="mt-1 text-xs font-medium">{diagnostic.nextActorLabel}</div>
                  <div className="mt-1 text-xs text-muted-foreground">{diagnostic.guidance}</div>
                  {check.details_url && (
                    <a
                      href={check.details_url}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-2 inline-flex items-center gap-1 text-xs text-blue-300 hover:text-blue-200"
                    >
                      查看插件仓库 Actions 运行
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
                {retry && !verificationDegraded && (
                  <div className={`mt-2 text-xs font-medium ${
                    check.execution_state === "idle" && check.conclusion === "error"
                      ? "text-red-300"
                      : "text-blue-200"
                  }`}>
                    {retry}
                  </div>
                )}
                {check.failure_message && (
                  <details className="mt-2 text-xs text-muted-foreground">
                    <summary className="cursor-pointer">内部诊断详情</summary>
                    <div className="mt-1 break-all text-red-300">{check.failure_message}</div>
                  </details>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className={execution.className}>
                  执行：{execution.label}
                </Badge>
                <Badge variant="outline" className={conclusion.className}>
                  结论：{conclusion.label}
                </Badge>
              </div>
              <Button
                variant="outline"
                size="sm"
                disabled={pending || action.disabled}
                onClick={() => onRun(check.check_id)}
              >
                {pending || check.execution_state === "running" ? (
                  <LoaderCircle className="mr-2 h-4 w-4 animate-spin" />
                ) : check.conclusion == null ? (
                  <Play className="mr-2 h-4 w-4" />
                ) : (
                  <RotateCcw className="mr-2 h-4 w-4" />
                )}
                {pending ? "正在入队" : action.label}
              </Button>
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}
