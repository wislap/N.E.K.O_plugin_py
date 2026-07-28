import { Activity, Database, ServerCog, TimerReset } from "lucide-react";
import {
  effectiveReviewWorkerHealth,
  reviewInfrastructureFailureSummary,
  reviewOperationsDataIsStale,
  reviewQueueActivityLabel,
  reviewWorkerHealthClass,
  reviewWorkerHealthLabel
} from "@/admin/reviewOperationsPresentation";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewOperations } from "@/services/adminApi";

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 font-medium">{value}</div>
    </div>
  );
}

export function ReviewWorkerOperationsPanel({
  operations,
  isLoading,
  isError
}: {
  operations?: ReviewOperations;
  isLoading: boolean;
  isError: boolean;
}) {
  if (isLoading && !operations) {
    return <Skeleton className="h-24 w-full rounded-lg" />;
  }
  if (isError && !operations) {
    return (
      <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
        Worker 运维状态读取失败，请检查 backend 日志。
      </div>
    );
  }
  if (!operations) return null;

  const dataIsStale = reviewOperationsDataIsStale(operations.generated_at);
  const workerHealth = new Map(
    operations.workers.map((worker) => [
      worker.worker_id,
      effectiveReviewWorkerHealth(worker.health, worker.last_seen_at)
    ])
  );
  const healthyWorkers = operations.workers.filter(
    (worker) => workerHealth.get(worker.worker_id) === "healthy"
  ).length;
  const cleanupTotal = operations.maintenance.cleanup_eligible_job_count
    + operations.maintenance.cleanup_eligible_evidence_run_count;

  return (
    <Card>
      <CardContent className="grid gap-4 p-4 xl:grid-cols-[1.3fr_repeat(3,minmax(0,1fr))] xl:items-center">
        {(isError || dataIsStale) && (
          <div className="rounded-md border border-orange-500/30 bg-orange-500/10 p-2 text-xs text-orange-200 xl:col-span-4">
            运维数据刷新中断或已经过期，健康状态已按最后心跳降级显示。
          </div>
        )}
        <div className="space-y-2">
          <div className="flex items-center gap-2 font-medium">
            <ServerCog className="h-4 w-4" />
            审核 Worker
          </div>
          <div className="flex flex-wrap gap-2">
            {operations.workers.length === 0 && (
              <Badge variant="outline" className="border-red-500/30 bg-red-500/10 text-red-300">
                未检测到实例
              </Badge>
            )}
            {operations.workers.map((worker) => {
              const health = workerHealth.get(worker.worker_id) ?? "stale";
              return (
                <Badge
                  key={worker.worker_id}
                  variant="outline"
                  className={reviewWorkerHealthClass(health)}
                  title={`最后心跳 ${new Date(worker.last_seen_at).toLocaleString()}`}
                >
                  {worker.worker_id} · {reviewWorkerHealthLabel(health)}
                  {worker.activity === "running" && worker.current_job_id
                    ? ` · 任务 #${worker.current_job_id}`
                    : ""}
                </Badge>
              );
            })}
          </div>
        </div>
        <div className="flex items-center gap-3">
          <Activity className="h-5 w-5 text-muted-foreground" />
          <Metric
            label="队列 / 运行"
            value={reviewQueueActivityLabel(operations.queue)}
          />
        </div>
        <div className="flex items-center gap-3">
          <TimerReset className="h-5 w-5 text-muted-foreground" />
          <Metric
            label="24h 平台执行异常（不含代码问题）"
            value={reviewInfrastructureFailureSummary(
              operations.queue.failed_last_24h,
              operations.queue.terminal_last_24h,
              operations.queue.failure_rate_last_24h
            )}
          />
        </div>
        <div className="flex items-center gap-3">
          <Database className="h-5 w-5 text-muted-foreground" />
          <Metric
            label="健康实例 / 待维护"
            value={`${healthyWorkers}/${operations.workers.length} · ${cleanupTotal}`}
          />
        </div>
        {operations.active_jobs.length > 0 && (
          <div className="flex flex-wrap gap-2 border-t pt-3 text-xs text-muted-foreground xl:col-span-4">
            {operations.active_jobs.map((job) => (
              <span key={job.job_id}>
                #{job.job_id} · {job.check_id} · {job.worker_id ?? "未知 Worker"}
                {job.lease_expires_at
                  ? ` · 租约至 ${new Date(job.lease_expires_at).toLocaleTimeString()}`
                  : ""}
              </span>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
