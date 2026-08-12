import { copy, currentLocale } from "../i18n/index.js";
import type { ReviewWorkerHealth } from "./reviewWorkerState.js";

type ReviewOperationsAlertInput = {
  generated_at: string;
  workers: Array<{
    health: ReviewWorkerHealth;
    last_seen_at: string;
  }>;
};

export type ReviewInfrastructureAlert = {
  tone: "warning" | "danger";
  title: string;
  description: string;
};

export function reviewInfrastructureAlert(
  operations: ReviewOperationsAlertInput,
  now = Date.now(),
): ReviewInfrastructureAlert | null {
  if (reviewOperationsDataIsStale(operations.generated_at, now)) {
    return {
      tone: "warning",
      title: copy("admin:auto.reviewOperationsPresentation.reviewOperationAndMaintenanceStatusHasExpired"),
      description: copy("admin:auto.reviewOperationsPresentation.unableToConfirmTheCurrentStatusOfThe"),
    };
  }
  const healthyWorkers = operations.workers.filter((worker) => (
    effectiveReviewWorkerHealth(worker.health, worker.last_seen_at, now) === "healthy"
  ));
  if (healthyWorkers.length === 0) {
    return {
      tone: "danger",
      title: copy("admin:auto.reviewOperationsPresentation.auditWorkerIsUnavailable"),
      description: copy("admin:auto.reviewOperationsPresentation.thereAreCurrentlyNoHealthyAuditWorkersAnd"),
    };
  }
  return null;
}

export function reviewWorkerHealthLabel(health: ReviewWorkerHealth) {
  if (health === "healthy") return copy("admin:auto.reviewOperationsPresentation.healthy");
  if (health === "stale") return copy("admin:auto.reviewOperationsPresentation.heartbeatTimeout");
  return copy("admin:auto.reviewOperationsPresentation.offline");
}

export function reviewWorkerHealthClass(health: ReviewWorkerHealth) {
  if (health === "healthy") {
    return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  }
  if (health === "stale") {
    return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  }
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

export function reviewFailureRateLabel(rate: number) {
  return `${Math.round(rate * 100)}%`;
}

export function reviewInfrastructureFailureSummary(
  failed: number,
  terminal: number,
  rate: number
) {
  return `${failed} / ${terminal} · ${reviewFailureRateLabel(rate)}`;
}

type ReviewQueueActivity = {
  queued: number;
  running: number;
  retry_scheduled?: number;
  next_retry_at?: string | null;
};

export function reviewQueueActivityLabel(queue: ReviewQueueActivity) {
  const retrySuffix = queue.retry_scheduled
    ? copy("admin:auto.reviewOperationsPresentation.autoRetryValue", { value1: queue.retry_scheduled })
    : "";
  const nextRetry = queue.retry_scheduled && queue.next_retry_at
    ? copy("admin:auto.reviewOperationsPresentation.nextTimeValue", { value1: new Date(queue.next_retry_at).toLocaleTimeString(currentLocale(), {
        hour: "2-digit",
        minute: "2-digit"
      }) })
    : "";
  return `${queue.queued}${retrySuffix} / ${queue.running}${nextRetry}`;
}

export function reviewOperationsDataIsStale(
  generatedAt: string,
  now = Date.now()
) {
  return now - new Date(generatedAt).getTime() > 45_000;
}

export function effectiveReviewWorkerHealth(
  health: ReviewWorkerHealth,
  lastSeenAt: string,
  now = Date.now()
): ReviewWorkerHealth {
  if (health === "offline") return "offline";
  return now - new Date(lastSeenAt).getTime() > 45_000 ? "stale" : health;
}
