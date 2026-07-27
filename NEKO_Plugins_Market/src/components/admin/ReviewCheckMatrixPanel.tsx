import { LoaderCircle, Play, RotateCcw, TableProperties } from "lucide-react";
import {
  reviewCheckAction,
  reviewCheckConclusionPresentation,
  reviewCheckExecutionPresentation,
  reviewCheckRetryPresentation
} from "@/admin/reviewCheckPresentation";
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
          执行状态、检查结论与批准门禁分别计算；每项检查可独立重试。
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
          const execution = reviewCheckExecutionPresentation(check.execution_state);
          const conclusion = reviewCheckConclusionPresentation(check.conclusion);
          const retry = reviewCheckRetryPresentation(check);
          const pending = pendingCheckId === check.check_id;
          return (
            <div key={check.check_id} className="grid gap-3 rounded-md border p-3 lg:grid-cols-[minmax(0,1fr)_auto_auto] lg:items-center">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{check.label}</span>
                  <Badge variant="outline">{check.category}</Badge>
                  {check.required && <Badge variant="outline">必需</Badge>}
                  {check.blocking && <Badge variant="outline">参与门禁</Badge>}
                  {check.waivable && <Badge variant="outline">可豁免</Badge>}
                </div>
                <div className="mt-2 text-xs text-muted-foreground">
                  {check.finding_count} 项发现
                  {check.config_version ? ` · ${check.config_version}` : ""}
                  {check.completed_at ? ` · ${new Date(check.completed_at).toLocaleString()}` : ""}
                </div>
                {retry && (
                  <div className={`mt-2 text-xs font-medium ${
                    check.execution_state === "idle" && check.conclusion === "error"
                      ? "text-red-300"
                      : "text-blue-200"
                  }`}>
                    {retry}
                  </div>
                )}
                {check.failure_message && (
                  <div className="mt-2 text-sm text-red-300">{check.failure_message}</div>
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
