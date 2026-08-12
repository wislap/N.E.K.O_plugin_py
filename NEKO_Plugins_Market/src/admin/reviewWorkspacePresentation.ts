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

function diagnosticProgress(
  checks: readonly MatrixCheckSummary[],
): ReviewProgressPresentation | null {
  const check = checks.find((candidate) => candidate.diagnostic_code);
  if (!check?.diagnostic_code) return null;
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
    description: `${presentation.summary} ${presentation.guidance}`,
    nextActorLabel: presentation.nextActorLabel,
    tone: presentation.diagnosticTone,
    actionLabel: null,
    findingLabel: findingLabel(check.finding_count),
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
  if (diagnostic) return diagnostic;
  const finding = findingLabel(progress.automated_check?.finding_count ?? 0);
  if (progress.phase === "checking") {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.readingGithubVerificationStatus"),
      description: copy("admin:auto.reviewWorkspacePresentation.theMarketIsReadingTheGithubActionsVerification"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepWaitForGithubVerificationStatus"),
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "author_action") {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.githubActionsVerificationFailed"),
      description: copy("admin:auto.reviewWorkspacePresentation.theGithubActionsVerificationOfThePlugIn"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepWaitingForTheAuthorToFix"),
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "system_attention") {
    if (progress.automated_check?.conclusion == null) {
      return {
        title: copy("admin:auto.reviewApprovalPresentation.waitingToReadWarehouseVerificationStatus"),
        description: copy("admin:auto.reviewWorkspacePresentation.standardVerifyCiIsAnOptionalEnhancementPlease"),
        nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepReadTheCurrentCommitVerificationStatus"),
        tone: "neutral",
        actionLabel: copy("admin:auto.reviewCheckPresentation.readVerificationStatus"),
        findingLabel: finding,
      };
    }
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.githubVerificationStatusAbnormal"),
      description: copy("admin:auto.reviewWorkspacePresentation.marketFailedToReadTheTrustedGithubActions"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepAdministratorProcessing"),
      tone: "danger",
      actionLabel: copy("admin:auto.reviewCheckPresentation.rereadVerificationStatus"),
      findingLabel: finding,
    };
  }
  if (progress.phase === "awaiting_human") {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.githubActionsVerificationPassed"),
      description: copy("admin:auto.reviewWorkspacePresentation.theGithubActionsVerificationOfTheCurrentCommit"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepManualReviewCanBeTakenOver"),
      tone: "success",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "degraded_review") {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.notAutomaticallyVerifiedManualReview"),
      description: progress.description,
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepManualVerificationByAuditor"),
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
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
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.readingGithubVerificationStatus"),
      description: copy("admin:auto.reviewWorkspacePresentation.theMarketIsReadingTheGithubActionsEvidence"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepWaitForVerificationStatusUpdate"),
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (checks.some((check) => check.conclusion === "error" || check.conclusion === "stale")) {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.githubVerificationStatusReadingException"),
      description: copy("admin:auto.reviewWorkspacePresentation.marketFailedToReadTheTrustedVerificationConclusion"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepAdministratorProcessing"),
      tone: "danger",
      actionLabel: copy("admin:auto.reviewCheckPresentation.rereadVerificationStatus"),
      findingLabel: finding,
    };
  }
  if (checks.some((check) => check.conclusion === "failed")) {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.githubActionsVerificationFailed"),
      description: copy("admin:auto.reviewWorkspacePresentation.foundValueIssuesWaitForTheAuthorTo", { value1: findingCount }),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepWaitingForTheAuthorToFix"),
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (checks.length > 0 && checks.every((check) => check.conclusion === "passed" || check.conclusion === "waived")) {
    return {
      title: copy("admin:auto.reviewWorkspacePresentation.githubActionsVerificationCompleted"),
      description: copy("admin:auto.reviewWorkspacePresentation.theCurrentSnapshotCanEnterManualReview"),
      nextActorLabel: copy("admin:auto.reviewWorkspacePresentation.nextStepManualReviewCanBeTakenOver"),
      tone: "success",
      actionLabel: null,
      findingLabel: finding,
    };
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
