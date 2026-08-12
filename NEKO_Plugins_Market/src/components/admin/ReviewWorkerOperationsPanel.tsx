import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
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
        {copy("admin:auto.reviewWorkerOperationsPanel.failedToReadWorkerOperationAndMaintenanceStatus")}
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
            {copy("admin:auto.reviewWorkerOperationsPanel.theOperationAndMaintenanceDataRefreshIsInterrupted")}
          </div>
        )}
        <div className="space-y-2">
          <div className="flex items-center gap-2 font-medium">
            <ServerCog className="h-4 w-4" />
            {copy("admin:auto.reviewWorkerOperationsPanel.reviewWorker")}
          </div>
          <div className="flex flex-wrap gap-2">
            {operations.workers.length === 0 && (
              <Badge variant="outline" className="border-red-500/30 bg-red-500/10 text-red-300">
                {copy("admin:auto.reviewWorkerOperationsPanel.instanceNotDetected")}
              </Badge>
            )}
            {operations.workers.map((worker) => {
              const health = workerHealth.get(worker.worker_id) ?? "stale";
              return (
                <Badge
                  key={worker.worker_id}
                  variant="outline"
                  className={reviewWorkerHealthClass(health)}
                  title={copy("admin:auto.reviewWorkerOperationsPanel.lastHeartbeatValue", { value1: formatDateTime(worker.last_seen_at, currentLocale()) })}
                >
                  {worker.worker_id} · {reviewWorkerHealthLabel(health)}
                  {worker.activity === "running" && worker.current_job_id
                    ? copy("admin:auto.reviewWorkerOperationsPanel.taskValue", { value1: worker.current_job_id })
                    : ""}
                </Badge>
              );
            })}
          </div>
        </div>
        <div className="flex items-center gap-3">
          <Activity className="h-5 w-5 text-muted-foreground" />
          <Metric
            label={copy("admin:auto.reviewWorkerOperationsPanel.queueRun")}
            value={reviewQueueActivityLabel(operations.queue)}
          />
        </div>
        <div className="flex items-center gap-3">
          <TimerReset className="h-5 w-5 text-muted-foreground" />
          <Metric
            label={copy("admin:auto.reviewWorkerOperationsPanel.24hPlatformExecutionExceptionExcludingCodeProblems")}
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
            label={copy("admin:auto.reviewWorkerOperationsPanel.healthyInstanceToBeMaintained")}
            value={`${healthyWorkers}/${operations.workers.length} · ${cleanupTotal}`}
          />
        </div>
        {operations.active_jobs.length > 0 && (
          <div className="flex flex-wrap gap-2 border-t pt-3 text-xs text-muted-foreground xl:col-span-4">
            {operations.active_jobs.map((job) => (
              <span key={job.job_id}>
                #{job.job_id} · {job.check_id} · {job.worker_id ?? copy("admin:auto.reviewWorkerOperationsPanel.unknownWorker")}
                {job.lease_expires_at
                  ? copy("admin:auto.reviewWorkerOperationsPanel.leaseToValue", { value1: formatDateTime(job.lease_expires_at, currentLocale(), { year: undefined, month: undefined, day: undefined, second: undefined }) })
                  : ""}
              </span>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
