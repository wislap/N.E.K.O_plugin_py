import type { ReviewApprovalStatus } from "./reviewApprovalStatus.js";

type AutomatedCheckForWaiver = {
  state: string;
  evidence_run_id?: number | null;
  waiver?: { id: number } | null;
  waiver_eligible?: boolean;
};

export function canWaiveAutomatedCheckResult(check: AutomatedCheckForWaiver) {
  return check.waiver_eligible === true
    && check.state === "failed"
    && typeof check.evidence_run_id === "number"
    && check.waiver == null;
}

export function reviewApprovalStatusLabel(
  status: ReviewApprovalStatus,
  verificationDegraded = false,
) {
  if (status === "ready" && verificationDegraded) {
    return "可人工审核（未自动验证）";
  }
  if (status === "ready") return "可以通过";
  if (status === "waiting") return "等待读取仓库验证状态";
  if (status === "attention") return "检查异常，需处理";
  return "暂不可通过";
}

export function reviewApprovalStatusClass(status: ReviewApprovalStatus) {
  if (status === "ready") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (status === "waiting") return "border-blue-500/30 bg-blue-500/10 text-blue-300";
  if (status === "attention") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  return "border-red-500/30 bg-red-500/10 text-red-300";
}
