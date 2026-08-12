import { copy, currentLocale } from "../i18n/index.js";
import type {
  ReviewCheckConclusion,
  ReviewCheckExecutionState
} from "./reviewCheckState.js";
import {
  isDegradedPluginVerification,
  presentVerificationCheck,
  type VerificationCheckPresentationInput,
} from "../lib/submission-review-presentation.js";

function executionPresentation(): Record<ReviewCheckExecutionState, { label: string; className: string }> {
  return {
    idle: { label: copy("admin:auto.reviewCheckPresentation.idle"), className: "border-slate-500/30 bg-slate-500/10 text-slate-300" },
    queued: { label: copy("admin:auto.reviewCheckPresentation.queuing"), className: "border-blue-500/30 bg-blue-500/10 text-blue-200" },
    running: { label: copy("admin:auto.reviewCheckPresentation.running"), className: "border-blue-500/30 bg-blue-500/10 text-blue-200" }
  };
}

function conclusionPresentation(): Record<ReviewCheckConclusion, { label: string; className: string }> {
  return {
    passed: { label: copy("admin:auto.reviewCheckPresentation.pass"), className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" },
    failed: { label: copy("admin:auto.reviewCheckPresentation.failed"), className: "border-red-500/30 bg-red-500/10 text-red-300" },
    error: { label: copy("admin:auto.reviewCheckPresentation.abnormalOperation"), className: "border-red-500/30 bg-red-500/10 text-red-300" },
    waived: { label: copy("admin:auto.reviewCheckPresentation.exempted"), className: "border-orange-500/30 bg-orange-500/10 text-orange-200" },
    stale: { label: copy("admin:auto.reviewCheckPresentation.resultsHaveExpired"), className: "border-red-500/30 bg-red-500/10 text-red-300" }
  };
}

export function reviewCheckExecutionPresentation(state: ReviewCheckExecutionState) {
  return executionPresentation()[state];
}

export function reviewCheckConclusionPresentation(conclusion: ReviewCheckConclusion | null) {
  return conclusion == null
    ? { label: copy("admin:auto.reviewCheckPresentation.noConclusionYet"), className: "border-slate-500/30 bg-slate-500/10 text-slate-300" }
    : conclusionPresentation()[conclusion];
}

export function reviewCheckBadgePresentation(
  check: VerificationCheckPresentationInput,
) {
  const diagnostic = presentVerificationCheck(check);
  const verificationDegraded = isDegradedPluginVerification(check);
  const execution = verificationDegraded
    ? {
        label: copy("admin:auto.reviewCheckPresentation.statusRead"),
        className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
      }
    : reviewCheckExecutionPresentation(check.execution_state);
  const conclusion = verificationDegraded
    ? {
        label: copy("admin:auto.reviewCheckPresentation.notAutomaticallyVerified"),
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
  if (executionState === "queued") return { label: copy("admin:auto.reviewCheckPresentation.waitingForReadingResults"), disabled: true };
  if (executionState === "running") return { label: copy("admin:auto.reviewCheckPresentation.readingResults"), disabled: true };
  if (refreshRequiresRevision) {
    return { label: copy("admin:auto.reviewCheckPresentation.waitingForTheAuthorToSubmitANew"), disabled: true };
  }
  return conclusion == null
    ? { label: copy("admin:auto.reviewCheckPresentation.readVerificationStatus"), disabled: false }
    : { label: copy("admin:auto.reviewCheckPresentation.rereadVerificationStatus"), disabled: false };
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
  if (Number.isNaN(date.getTime())) return copy("admin:auto.reviewCheckPresentation.later");
  return date.toLocaleTimeString(currentLocale(), {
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
    return copy("admin:auto.reviewCheckPresentation.automaticRetryPendingTriedValueValueValueRetry", { value1: attemptCount, value2: maxAttempts, value3: retryTimeLabel(check.next_retry_at) });
  }
  if (check.execution_state === "running" && attemptCount > 1) {
    return copy("admin:auto.reviewCheckPresentation.automaticallyRetryingValueValueTimes", { value1: attemptCount, value2: maxAttempts });
  }
  if (check.execution_state === "idle" && check.conclusion === "error") {
    const prefix = attemptCount >= maxAttempts ? copy("admin:auto.reviewCheckPresentation.automaticRetryHasEnded") : copy("admin:auto.reviewCheckPresentation.statusReadingTerminated");
    return copy("admin:auto.reviewCheckPresentation.valueAttemptedValueTimesCanBeRereadManually", { value1: prefix, value2: attemptCount });
  }
  return null;
}
