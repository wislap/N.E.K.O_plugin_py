import type {
  ReviewCheckConclusion,
  ReviewCheckExecutionState
} from "./reviewCheckState.js";

const executionPresentation: Record<ReviewCheckExecutionState, { label: string; className: string }> = {
  idle: { label: "空闲", className: "border-slate-500/30 bg-slate-500/10 text-slate-300" },
  queued: { label: "排队中", className: "border-blue-500/30 bg-blue-500/10 text-blue-200" },
  running: { label: "运行中", className: "border-blue-500/30 bg-blue-500/10 text-blue-200" }
};

const conclusionPresentation: Record<ReviewCheckConclusion, { label: string; className: string }> = {
  passed: { label: "通过", className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" },
  failed: { label: "未通过", className: "border-red-500/30 bg-red-500/10 text-red-300" },
  error: { label: "运行异常", className: "border-red-500/30 bg-red-500/10 text-red-300" },
  waived: { label: "已豁免", className: "border-orange-500/30 bg-orange-500/10 text-orange-200" },
  stale: { label: "结果已过期", className: "border-red-500/30 bg-red-500/10 text-red-300" }
};

export function reviewCheckExecutionPresentation(state: ReviewCheckExecutionState) {
  return executionPresentation[state];
}

export function reviewCheckConclusionPresentation(conclusion: ReviewCheckConclusion | null) {
  return conclusion == null
    ? { label: "尚无结论", className: "border-slate-500/30 bg-slate-500/10 text-slate-300" }
    : conclusionPresentation[conclusion];
}

export function reviewCheckAction(
  executionState: ReviewCheckExecutionState,
  conclusion: ReviewCheckConclusion | null
) {
  if (executionState === "queued") return { label: "检查排队中", disabled: true };
  if (executionState === "running") return { label: "检查运行中", disabled: true };
  return conclusion == null
    ? { label: "运行检查", disabled: false }
    : { label: "重新运行", disabled: false };
}
