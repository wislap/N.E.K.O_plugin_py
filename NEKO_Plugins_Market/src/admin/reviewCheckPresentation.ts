import type {
  ReviewCheckConclusion,
  ReviewCheckExecutionState
} from "./reviewCheckState.js";
import {
  isDegradedPluginVerification,
  presentVerificationCheck,
  type VerificationCheckPresentationInput,
} from "../lib/submission-review-presentation.js";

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

export function reviewCheckBadgePresentation(
  check: VerificationCheckPresentationInput,
) {
  const diagnostic = presentVerificationCheck(check);
  const verificationDegraded = isDegradedPluginVerification(check);
  const execution = verificationDegraded
    ? {
        label: "状态已读取",
        className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
      }
    : reviewCheckExecutionPresentation(check.execution_state);
  const conclusion = verificationDegraded
    ? {
        label: "未自动验证",
        className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
      }
    : reviewCheckConclusionPresentation(check.conclusion);

  return {
    diagnostic,
    verificationDegraded,
    execution: { ...execution, label: diagnostic.executionLabel },
    conclusion: { ...conclusion, label: diagnostic.conclusionLabel },
  };
}

export function reviewCheckAction(
  executionState: ReviewCheckExecutionState,
  conclusion: ReviewCheckConclusion | null,
  refreshRequiresRevision = false,
) {
  if (executionState === "queued") return { label: "等待读取结果", disabled: true };
  if (executionState === "running") return { label: "正在读取结果", disabled: true };
  if (refreshRequiresRevision) {
    return { label: "等待作者提交新 Revision", disabled: true };
  }
  return conclusion == null
    ? { label: "读取验证状态", disabled: false }
    : { label: "重新读取验证状态", disabled: false };
}

type ReviewCheckRetryState = {
  execution_state: ReviewCheckExecutionState;
  conclusion: ReviewCheckConclusion | null;
  attempt_count?: number;
  max_attempts?: number;
  next_retry_at?: string | null;
  diagnostic_code?: string | null;
};

function retryTimeLabel(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "稍后";
  return date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit"
  });
}

export function reviewCheckRetryPresentation(check: ReviewCheckRetryState) {
  const attemptCount = check.attempt_count;
  const maxAttempts = check.max_attempts;
  if (!attemptCount || !maxAttempts) return null;
  if (check.diagnostic_code === "workflow_not_run") {
    return null;
  }
  if (check.execution_state === "queued" && check.next_retry_at) {
    return `自动重试等待中 · 已尝试 ${attemptCount}/${maxAttempts} · ${retryTimeLabel(check.next_retry_at)} 重试`;
  }
  if (check.execution_state === "running" && attemptCount > 1) {
    return `自动重试中 · 第 ${attemptCount}/${maxAttempts} 次`;
  }
  if (check.execution_state === "idle" && check.conclusion === "error") {
    const prefix = attemptCount >= maxAttempts ? "自动重试已结束" : "状态读取已终止";
    return `${prefix} · 共尝试 ${attemptCount} 次 · 可手动重新读取`;
  }
  return null;
}
