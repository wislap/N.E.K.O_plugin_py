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
      title: "审核运维状态已过期",
      description: "无法确认 Worker 的当前状态，请到审核总览检查基础设施。",
    };
  }
  const healthyWorkers = operations.workers.filter((worker) => (
    effectiveReviewWorkerHealth(worker.health, worker.last_seen_at, now) === "healthy"
  ));
  if (healthyWorkers.length === 0) {
    return {
      tone: "danger",
      title: "审核 Worker 不可用",
      description: "当前没有健康的审核 Worker，自动验证可能无法继续。",
    };
  }
  return null;
}

export function reviewWorkerHealthLabel(health: ReviewWorkerHealth) {
  if (health === "healthy") return "健康";
  if (health === "stale") return "心跳超时";
  return "已离线";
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
    ? `（自动重试 ${queue.retry_scheduled}）`
    : "";
  const nextRetry = queue.retry_scheduled && queue.next_retry_at
    ? ` · 下次 ${new Date(queue.next_retry_at).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit"
      })}`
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
