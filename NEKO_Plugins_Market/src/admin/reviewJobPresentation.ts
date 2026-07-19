import type { ReviewJobStatus } from "./reviewJobStatus.js";

interface ReviewJobState {
  status: ReviewJobStatus;
  attempt_count: number;
}

export interface ReviewJobAction {
  label: string;
  disabled: boolean;
  statusLabel: string;
}

export function reviewJobAction(jobs: ReviewJobState[]): ReviewJobAction {
  const latest = jobs[0];
  if (!latest) {
    return { label: "运行自动审核", disabled: false, statusLabel: "尚未运行" };
  }
  if (latest.status === "queued") {
    return { label: "已排队", disabled: true, statusLabel: "等待 Worker 领取" };
  }
  if (latest.status === "running") {
    return { label: "审核运行中", disabled: true, statusLabel: `正在执行 · 第 ${latest.attempt_count} 次尝试` };
  }
  if (latest.status === "failed") {
    return { label: "重新运行自动审核", disabled: false, statusLabel: "执行失败" };
  }
  return { label: "重新运行自动审核", disabled: false, statusLabel: "执行完成" };
}
