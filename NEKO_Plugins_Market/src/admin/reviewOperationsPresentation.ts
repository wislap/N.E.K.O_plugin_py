import type { ReviewWorkerHealth } from "./reviewWorkerState.js";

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
