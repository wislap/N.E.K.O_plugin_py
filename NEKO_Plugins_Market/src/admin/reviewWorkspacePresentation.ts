import { copy } from "../i18n/index.js";
import type { SubmissionReviewProgress } from "../lib/review-progress.js";
import {
  presentVerificationCheck,
  type VerificationCheckPresentationInput,
} from "../lib/submission-review-presentation.js";

type MatrixCheckSummary = VerificationCheckPresentationInput;

export type ReviewQueueBucket = "reviewer" | "author" | "system";
export type ReviewQueueFilter = ReviewQueueBucket | "all";

type QueueProgress = Pick<SubmissionReviewProgress, "next_actor">;
type QueueSubmission = {
  review_progress?: QueueProgress | null;
};

export function reviewQueueBucket(progress?: QueueProgress | null): ReviewQueueBucket {
  if (progress?.next_actor === "author") return "author";
  if (progress?.next_actor === "system") return "system";
  return "reviewer";
}

export function reviewQueueBucketPresentation(bucket: ReviewQueueBucket) {
  if (bucket === "author") {
    return {
      label: copy("admin:auto.reviewWorkspacePresentation.waitingForAuthor"),
      description: copy("admin:auto.reviewWorkspacePresentation.waitingForTheAuthorToFixOrAdd"),
      tone: "neutral" as const,
    };
  }
  if (bucket === "system") {
    return {
      label: copy("admin:auto.reviewWorkspacePresentation.theSystemIsProcessing"),
      description: copy("admin:auto.reviewWorkspacePresentation.automaticVerificationIsBeingReadOrExecuted"),
      tone: "info" as const,
    };
  }
  return {
    label: copy("admin:auto.reviewWorkspacePresentation.needReview"),
    description: copy("admin:auto.reviewWorkspacePresentation.requiresAuditorJudgmentOrAction"),
    tone: "warning" as const,
  };
}

export function filterReviewQueue<T extends QueueSubmission>(
  items: readonly T[],
  filter: ReviewQueueFilter,
) {
  return items.filter(
    (item) => filter === "all" || reviewQueueBucket(item.review_progress) === filter,
  );
}

export type ReviewProgressPresentation = {
  title: string;
  description: string;
  nextActorLabel: string;
  tone: "neutral" | "info" | "warning" | "danger" | "success";
  actionLabel: string | null;
  findingLabel: string | null;
};

export function reviewSubmissionStatusLabel(status: "draft" | "submitted" | "in_review" | "closed") {
  if (status === "submitted") return copy("admin:auto.reviewWorkspacePresentation.submitted");
  if (status === "in_review") return copy("admin:auto.reviewWorkspacePresentation.underManualReview");
  if (status === "closed") return copy("admin:auto.reviewWorkspacePresentation.closed");
  return copy("admin:auto.reviewWorkspacePresentation.draft");
}

export function reviewSubmissionWaitLabel(value: string | null | undefined, now = new Date()) {
  if (!value) return copy("admin:auto.reviewWorkspacePresentation.notSubmittedYet");
  const submittedAt = new Date(value);
  if (Number.isNaN(submittedAt.getTime())) return copy("admin:auto.reviewWorkspacePresentation.submissionTimeUnknown");
  const elapsedHours = Math.max(0, Math.floor((now.getTime() - submittedAt.getTime()) / 3_600_000));
  if (elapsedHours < 1) return copy("admin:auto.reviewWorkspacePresentation.justSubmitted");
  const days = Math.floor(elapsedHours / 24);
  const hours = elapsedHours % 24;
  if (days === 0) return copy("admin:auto.reviewWorkspacePresentation.waitedValueHours", { value1: hours });
  return hours === 0 ? copy("admin:auto.reviewWorkspacePresentation.waitedValueDays", { value1: days }) : copy("admin:auto.reviewWorkspacePresentation.waitedValueDaysValueHours", { value1: days, value2: hours });
}

function findingLabel(count: number) {
  return count > 0 ? copy("admin:auto.reviewWorkspacePresentation.valueFound", { value1: count }) : null;
}

function checkProgress(check: MatrixCheckSummary): ReviewProgressPresentation {
  const presentation = presentVerificationCheck({
    check_id: check.check_id ?? "plugin.verify",
    execution_state: check.execution_state,
    conclusion: check.conclusion,
    finding_count: check.finding_count,
    diagnostic_code: check.diagnostic_code,
    diagnostic_message: check.diagnostic_message,
  });
  return {
    title: presentation.reviewTitle,
    description: presentation.guidance,
    nextActorLabel: presentation.nextActorLabel,
    tone: check.diagnostic_code
      ? presentation.diagnosticTone
      : presentation.tone,
    actionLabel: presentation.refreshAudience === "reviewer"
      ? presentation.refreshLabel
      : null,
    findingLabel: findingLabel(check.finding_count),
  };
}

function diagnosticProgress(
  checks: readonly MatrixCheckSummary[],
): ReviewProgressPresentation | null {
  const check = checks.find((candidate) => candidate.diagnostic_code);
  return check?.diagnostic_code ? checkProgress(check) : null;
}

function withStartReviewAction(
  presentation: ReviewProgressPresentation,
): ReviewProgressPresentation {
  return {
    ...presentation,
    actionLabel: copy("admin:auto.reviewWorkspace.takeOverManualReview"),
  };
}

function presentProgress(
  progress: SubmissionReviewProgress,
  checks: readonly MatrixCheckSummary[],
): ReviewProgressPresentation {
  const diagnostic = progress.phase === "checking"
    || progress.phase === "author_action"
    || progress.phase === "system_attention"
    || progress.phase === "degraded_review"
    ? diagnosticProgress(checks)
    : null;
  if (diagnostic) {
    return progress.phase === "degraded_review"
      ? withStartReviewAction(diagnostic)
      : diagnostic;
  }
  const finding = findingLabel(progress.automated_check?.finding_count ?? 0);
  if (progress.phase === "degraded_review") {
    return withStartReviewAction({
      title: copy("review:auto.submissionReviewPresentation.statusConfigurationMissingTitle"),
      description: copy("review:auto.submissionReviewPresentation.statusConfigurationMissingGuidance"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.handledByAdministratorOrReviewer"),
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    });
  }
  if (
    progress.automated_check
    && ["checking", "author_action", "system_attention", "awaiting_human"].includes(progress.phase)
  ) {
    const presentation = checkProgress({
      check_id: "plugin.verify",
      execution_state: progress.automated_check.execution_state,
      conclusion: progress.automated_check.conclusion,
      finding_count: progress.automated_check.finding_count,
      diagnostic_code: progress.diagnostic_code,
    });
    return progress.phase === "awaiting_human"
      ? withStartReviewAction(presentation)
      : presentation;
  }
  if (progress.phase === "human_review") {
    return {
      title: progress.title,
      description: progress.description,
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepContinueManualReview"),
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  return {
    title: progress.title,
    description: progress.description,
    nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.processHasEnded"),
    tone: "neutral",
    actionLabel: null,
    findingLabel: finding,
  };
}

function fallbackProgress(checks: readonly MatrixCheckSummary[]): ReviewProgressPresentation {
  const findingCount = checks.reduce((total, check) => total + check.finding_count, 0);
  const finding = findingLabel(findingCount);
  if (checks.some((check) => check.execution_state === "queued" || check.execution_state === "running")) {
    return checkProgress(checks.find(
      (check) => check.execution_state === "queued" || check.execution_state === "running",
    )!);
  }
  if (checks.some((check) => check.conclusion === "error" || check.conclusion === "stale")) {
    return checkProgress(checks.find(
      (check) => check.conclusion === "error" || check.conclusion === "stale",
    )!);
  }
  if (checks.some((check) => check.conclusion === "failed")) {
    return checkProgress({
      ...checks.find((check) => check.conclusion === "failed")!,
      finding_count: findingCount,
    });
  }
  if (checks.length > 0 && checks.every((check) => check.conclusion === "passed" || check.conclusion === "waived")) {
    return withStartReviewAction(checkProgress(checks[0]!));
  }
  return {
    title: copy("admin:auto.reviewApprovalPresentation.waitingToReadWarehouseVerificationStatus"),
    description: copy("admin:auto.reviewWorkspacePresentation.standardVerifyCiIsAnOptionalEnhancementIt"),
    nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepReadTheCurrentCommitVerificationStatus"),
    tone: "neutral",
    actionLabel: null,
    findingLabel: finding,
  };
}

export function reviewProgressPresentation({
  progress,
  matrixChecks = [],
}: {
  progress?: SubmissionReviewProgress | null;
  matrixChecks?: readonly MatrixCheckSummary[];
}) {
  return progress ? presentProgress(progress, matrixChecks) : fallbackProgress(matrixChecks);
}
