import type { ReviewCheckState } from "./reviewCheckState.js";

function assertNever(value: never): never {
  throw new Error(`Unsupported review check state: ${value}`);
}

export function reviewCheckStateLabel(state: ReviewCheckState) {
  switch (state) {
    case "not_started": return "尚未运行";
    case "queued": return "排队中";
    case "running": return "运行中";
    case "passed": return "通过";
    case "failed": return "未通过";
    case "error": return "运行异常";
    case "waived": return "已豁免";
    case "stale": return "结果已过期";
    default: return assertNever(state);
  }
}

export function reviewCheckStateClass(state: ReviewCheckState) {
  switch (state) {
    case "passed": return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
    case "waived": return "border-orange-500/30 bg-orange-500/10 text-orange-200";
    case "queued":
    case "running": return "border-blue-500/30 bg-blue-500/10 text-blue-200";
    case "not_started": return "border-slate-500/30 bg-slate-500/10 text-slate-300";
    case "failed":
    case "error":
    case "stale": return "border-red-500/30 bg-red-500/10 text-red-300";
    default: return assertNever(state);
  }
}

export function reviewCheckAction(state: ReviewCheckState) {
  switch (state) {
    case "queued": return { label: "检查排队中", disabled: true };
    case "running": return { label: "检查运行中", disabled: true };
    case "not_started": return { label: "运行检查", disabled: false };
    case "passed":
    case "failed":
    case "error":
    case "waived":
    case "stale": return { label: "重新运行", disabled: false };
    default: return assertNever(state);
  }
}
