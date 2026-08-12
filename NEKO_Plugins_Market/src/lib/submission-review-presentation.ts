import { copy, currentLocale } from "../i18n/index.js";
import { ApiError } from "../services/http/errors.js";
import type { SubmissionReviewProgress } from "./review-progress.js";

export interface SubmissionReviewFinding {
  id: number;
  tool: string;
  rule_id?: string | null;
  severity: "critical" | "major" | "minor" | "nitpick";
  target_path?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  message: string;
}

interface SubmissionEvidencePresentationRun {
  id: number;
  check_id: string;
  completed_at: string;
  findings: SubmissionReviewFinding[];
}

export interface VerificationCheckPresentationInput {
  check_id?: string;
  plugin_id?: string;
  execution_state: "idle" | "queued" | "running";
  conclusion: "passed" | "failed" | "error" | "waived" | "stale" | null;
  finding_count: number;
  attempt_count?: number;
  max_attempts?: number;
  next_retry_at?: string | null;
  diagnostic_code?: string | null;
  diagnostic_message?: string | null;
}

function actorLabel(actor: SubmissionReviewProgress["next_actor"]) {
  return {
    author: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
    system: copy("review:auto.submissionReviewPresentation.theSystemIsProcessing"),
    reviewer: copy("review:auto.submissionReviewPresentation.waitingForReviewer"),
    none: copy("review:auto.submissionReviewPresentation.noProcessingRequired"),
  }[actor];
}

const degradedVerificationDiagnostics = new Set([
  "workflow_missing",
  "workflow_disabled",
  "workflow_not_run",
]);

function verificationConclusionLabel(
  conclusion: VerificationCheckPresentationInput["conclusion"],
) {
  if (conclusion === "passed") return copy("review:auto.submissionReviewPresentation.pass");
  if (conclusion === "failed") return copy("review:auto.submissionReviewPresentation.failed");
  if (conclusion === "error") return copy("review:auto.submissionReviewPresentation.abnormalOperation");
  if (conclusion === "waived") return copy("review:auto.submissionReviewPresentation.exempted");
  if (conclusion === "stale") return copy("review:auto.submissionReviewPresentation.resultsHaveExpired");
  return null;
}

export function isDegradedPluginVerification(
  check: Pick<
    VerificationCheckPresentationInput,
    "check_id" | "execution_state" | "diagnostic_code"
  >,
) {
  return check.check_id === "plugin.verify"
    && check.execution_state === "idle"
    && Boolean(
      check.diagnostic_code
      && degradedVerificationDiagnostics.has(check.diagnostic_code),
    );
}

export function presentSubmissionReviewProgress(
  progress: SubmissionReviewProgress & {
    finding_count?: number;
    findings?: SubmissionReviewFinding[];
    diagnostic_code?: string | null;
  }
) {
  const previousConclusion = progress.phase === "checking"
    ? verificationConclusionLabel(progress.automated_check?.conclusion ?? null)
    : null;
  const isRechecking = previousConclusion !== null;
  const acceptsVerificationDiagnostic = progress.phase === "checking"
    || progress.phase === "author_action"
    || progress.phase === "system_attention"
    || progress.phase === "degraded_review";
  const awaitsInitialVerificationRead = progress.phase === "system_attention"
    && progress.automated_check?.execution_state === "idle"
    && progress.automated_check.conclusion == null;
  const diagnostic = acceptsVerificationDiagnostic && progress.diagnostic_code
    ? verificationGuidance({
        check_id: "plugin.verify",
        execution_state: "idle",
        conclusion: "error",
        finding_count: progress.finding_count ?? 0,
        diagnostic_code: progress.diagnostic_code,
      })
    : null;
  const guidance = (() => {
    if (diagnostic) return diagnostic.guidance;
    if (awaitsInitialVerificationRead) {
      return copy("review:auto.submissionReviewPresentation.standardVerifyCiIsAnOptionalEnhancementPlease");
    }
    if (progress.phase === "author_action") {
      return copy("review:auto.submissionReviewPresentation.pleaseClickTheCheckboxBelowToFixThe");
    }
    if (progress.phase === "system_attention") {
      return copy("review:auto.submissionReviewPresentation.thereIsNoNeedToBlindlyModifyThe");
    }
    if (isRechecking) {
      return copy("review:auto.submissionReviewPresentation.marketIsReReadingTheGithubActionsVerification", { value1: previousConclusion });
    }
    if (progress.phase === "checking") {
      return copy("review:auto.submissionReviewPresentation.theMarketIsReadingTheGithubActionsVerification");
    }
    if (progress.phase === "awaiting_human") {
      return copy("review:auto.submissionReviewPresentation.githubActionsVerificationHasPassedAndIsWaiting");
    }
    if (progress.phase === "degraded_review") {
      return copy("review:auto.submissionReviewPresentation.theCurrentApplicationDoesNotHaveTheStandard");
    }
    if (progress.phase === "human_review") {
      return progress.next_actor === "author"
        ? copy("review:auto.submissionReviewPresentation.pleaseProcessManualReviewCommentsAndSubmitAn")
        : copy("review:auto.submissionReviewPresentation.theAuditorIsProcessingTheCurrentApplicationPlease");
    }
    return progress.description;
  })();

  return {
    title: diagnostic?.reviewTitle
      ?? (awaitsInitialVerificationRead
        ? copy("review:auto.submissionReviewPresentation.waitingToReadWarehouseVerificationStatus")
        : isRechecking
          ? copy("review:auto.submissionReviewPresentation.rereadingGithubVerificationStatus")
          : progress.title),
    description: diagnostic?.guidance
      ?? (awaitsInitialVerificationRead
        ? copy("review:auto.submissionReviewPresentation.theCurrentCommitHasNotYetReadThe")
        : isRechecking
          ? copy("review:auto.submissionReviewPresentation.marketIsReReadingTheCurrentCommitThe", { value1: previousConclusion })
          : progress.description),
    actorLabel: diagnostic?.progressActorLabel
      ?? (awaitsInitialVerificationRead
        ? copy("review:auto.submissionReviewPresentation.waitingForStatusRead")
        : progress.phase === "system_attention"
          ? copy("review:auto.submissionReviewPresentation.requiresPlatformProcessing")
          : actorLabel(progress.next_actor)),
    action: progress.phase === "author_action" || (
      progress.phase === "human_review" && progress.next_actor === "author"
    ) ? "submit_revision" as const : "none" as const,
    guidance,
    findings: (progress.findings ?? []).map((finding) => ({
      ...finding,
      rule: finding.rule_id ? `${finding.tool}/${finding.rule_id}` : finding.tool,
      location: finding.target_path
        ? `${finding.target_path}${finding.start_line ? `:${finding.start_line}` : ""}`
        : "-",
    })),
  };
}

export function latestSubmissionFindings(
  runs: SubmissionEvidencePresentationRun[]
) {
  const latestByCheck = new Map<string, (typeof runs)[number]>();
  for (const run of runs) {
    const current = latestByCheck.get(run.check_id);
    if (!current || (
      run.completed_at > current.completed_at
      || (run.completed_at === current.completed_at && run.id > current.id)
    )) {
      latestByCheck.set(run.check_id, run);
    }
  }
  return [...latestByCheck.values()].flatMap((run) => run.findings);
}

export function githubActionsUrl(repositoryUrl: string) {
  try {
    const parsed = new URL(repositoryUrl);
    if (parsed.protocol !== "https:" || parsed.hostname.toLowerCase() !== "github.com") {
      return null;
    }
    const parts = parsed.pathname.split("/").filter(Boolean);
    if (parts.length !== 2) return null;
    const repository = parts[1].replace(/\.git$/i, "");
    if (!repository) return null;
    return `https://github.com/${parts[0]}/${repository}/actions`;
  } catch {
    return null;
  }
}

function retryTimeLabel(value: string) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return copy("review:auto.submissionReviewPresentation.later");
  return parsed.toLocaleTimeString(currentLocale(), { hour: "2-digit", minute: "2-digit" });
}

type VerificationGuidance = {
  reviewTitle: string;
  nextActorLabel: string;
  progressActorLabel: string;
  guidance: string;
  diagnosticTone: "info" | "warning" | "danger";
  actionSteps?: readonly string[];
  showWorkflowTemplate?: boolean;
  refreshRequiresRevision?: boolean;
  appendRetrySummary?: boolean;
};

const evidenceContractDiagnostics = new Set([
  "workflow_not_standard",
  "workflow_evidence_missing",
  "workflow_evidence_invalid",
  "workflow_evidence_mismatch",
]);

export function verificationRequiresRevision(diagnosticCode?: string | null) {
  return Boolean(
    diagnosticCode && evidenceContractDiagnostics.has(diagnosticCode),
  );
}

function standardVerifyWorkflow(pluginId?: string) {
  const normalizedPluginId = pluginId?.trim();
  const safePluginId = normalizedPluginId && /^[a-z][a-z0-9_]*$/.test(normalizedPluginId)
    ? normalizedPluginId
    : "<plugin_id>";
  return `name: Verify N.E.K.O Plugin

on:
  push:
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  market_verify:
    uses: Project-N-E-K-O/N.E.K.O/.github/workflows/plugin-market-verify.yml@main
    with:
      plugin-id: ${safePluginId}
      neko-ref: main`;
}

let diagnosticGuidanceCache: {
  locale: ReturnType<typeof currentLocale>;
  value: Record<string, VerificationGuidance>;
} | null = null;

function diagnosticGuidance(): Record<string, VerificationGuidance> {
  const locale = currentLocale();
  if (diagnosticGuidanceCache?.locale === locale) {
    return diagnosticGuidanceCache.value;
  }
  const value: Record<string, VerificationGuidance> = {
  workflow_missing: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.notConnectedToStandardGithubActions"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepManualReviewByAuditors"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.waitingForReviewer"),
      guidance: copy("review:auto.submissionReviewPresentation.standardVerifyCiIsNotMandatoryCurrentApplications"),
      diagnosticTone: "warning",
  },
  workflow_disabled: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.standardGithubActionsAreNotEnabled"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepManualReviewByAuditors"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.waitingForReviewer"),
      guidance: copy("review:auto.submissionReviewPresentation.standardVerifyCiIsNotMandatoryCurrentApplications2"),
      diagnosticTone: "warning",
  },
  workflow_not_run: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.theCurrentCommitIsNotRunningStandardGithub"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepManualReviewByAuditors"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.waitingForReviewer"),
      guidance: copy("review:auto.submissionReviewPresentation.standardVerifyCiIsNotMandatoryAfterThe"),
      diagnosticTone: "warning",
  },
  workflow_running: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.plugInRepositoryVerifyCiIsRunning"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepWaitingForThePluginRepositoryVerify"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.verificationRunning"),
      guidance: copy("review:auto.submissionReviewPresentation.theVerificationActuallyRunsInThePlugIn"),
      diagnosticTone: "info",
  },
  workflow_failed: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.githubActionsVerificationFailed"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepTheAuthorChecksTheLogAnd"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
      guidance: copy("review:auto.submissionReviewPresentation.pleaseOpenTheGithubActionsRunLogTo"),
      diagnosticTone: "warning",
      actionSteps: [
        copy("review:auto.submissionReviewPresentation.openThisActionsRunAndFindTheFirst"),
        copy("review:auto.submissionReviewPresentation.fixIssuesReportedByRuffDependencySyncOr"),
        copy("review:auto.submissionReviewPresentation.pushTheNewCommitAndSubmitTheRevision"),
      ],
  },
  workflow_not_standard: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.actionsRunButNotMarketStandardValidation"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepAuthorAccessStandardVerificationJob"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
      guidance: copy("review:auto.submissionReviewPresentation.theCurrentActionsHaveBeenRunButIt"),
      diagnosticTone: "warning",
      actionSteps: [
        copy("review:auto.submissionReviewPresentation.addOrReplaceMarketVerifyJobInExisting"),
        copy("review:auto.submissionReviewPresentation.pushTheNewCommitAndWaitForThe"),
        copy("review:auto.submissionReviewPresentation.goBackToTheOriginalApplicationAndSubmit"),
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  workflow_evidence_missing: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.standardVerificationDoesNotGenerateMarketEvidence"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepTheAuthorReconnectsAndRunsThe"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
      guidance: copy("review:auto.submissionReviewPresentation.actionsHaveBeenCompletedButTheEvidenceRequired"),
      diagnosticTone: "warning",
      actionSteps: [
        copy("review:auto.submissionReviewPresentation.addOrVerifyMarketVerifyJobInExisting"),
        copy("review:auto.submissionReviewPresentation.pushTheNewCommitAndConfirmThatThe"),
        copy("review:auto.submissionReviewPresentation.goBackToTheOriginalApplicationAndSubmit"),
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  workflow_evidence_invalid: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.marketVerificationEvidenceIsInvalid"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepAuthorRegeneratesEvidenceUsingStandardWorkflow"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
      guidance: copy("review:auto.submissionReviewPresentation.marketHasFoundEvidenceButTheFileFormat"),
      diagnosticTone: "warning",
      actionSteps: [
        copy("review:auto.submissionReviewPresentation.useTheTemplateBelowToVerifyTheMarket"),
        copy("review:auto.submissionReviewPresentation.pushANewCommitAndLetTheStandard"),
        copy("review:auto.submissionReviewPresentation.submitARevisionBoundToTheNewCommit"),
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  workflow_evidence_mismatch: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.theVerificationEvidenceDoesNotBelongToThe"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepTheAuthorRerunsTheStandardWorkflow"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
      guidance: copy("review:auto.submissionReviewPresentation.actionsEvidenceIsInconsistentWithTheCommitRun"),
      diagnosticTone: "danger",
      actionSteps: [
        copy("review:auto.submissionReviewPresentation.confirmThatTheCommitDisplayedInThisApplication"),
        copy("review:auto.submissionReviewPresentation.useStandardWorkflowToGenerateNewEvidenceFor"),
        copy("review:auto.submissionReviewPresentation.returnToThisApplicationToReReadThe"),
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  github_rate_limited: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.marketIsProcessingGithubVerificationStatus"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepMarketAutomaticallyRetries"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.requiresMarketProcessing"),
      guidance: copy("review:auto.submissionReviewPresentation.thisIsATemporaryIssueWhenMarketReads"),
      diagnosticTone: "info",
      appendRetrySummary: true,
  },
  github_unavailable: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.marketIsProcessingGithubVerificationStatus"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepMarketAutomaticallyRetries"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.requiresMarketProcessing"),
      guidance: copy("review:auto.submissionReviewPresentation.thisIsATemporaryIssueWhenMarketReads"),
      diagnosticTone: "info",
      appendRetrySummary: true,
  },
  github_request_rejected: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.githubRepositoryAccessDenied"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepConfirmWarehouseAccessStatus"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.requiresConfirmationOfWarehouseAccess"),
      guidance: copy("review:auto.submissionReviewPresentation.pleaseConfirmThatTheWarehouseIsAccessibleAnd"),
      diagnosticTone: "danger",
  },
  review_persistence_failed: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.marketFailedToSaveVerificationResults"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepMarketAdministratorProcessing"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.requiresMarketProcessing"),
      guidance: copy("review:auto.submissionReviewPresentation.githubVerificationHasReturnedButMarketFailedTo"),
      diagnosticTone: "danger",
  },
  verification_error: {
      reviewTitle: copy("review:auto.submissionReviewPresentation.githubVerificationStatusAbnormal"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepMarketAdministratorProcessing"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.requiresMarketProcessing"),
      guidance: copy("review:auto.submissionReviewPresentation.theMarketFailedToReadTheCredibleVerification"),
      diagnosticTone: "danger",
  },
  };
  diagnosticGuidanceCache = { locale, value };
  return value;
}

function verificationGuidance(check: VerificationCheckPresentationInput): VerificationGuidance {
  if (
    check.diagnostic_code === "workflow_not_run"
    && (check.execution_state === "queued" || check.execution_state === "running")
  ) {
    return {
      reviewTitle: copy("review:auto.submissionReviewPresentation.waitingForWarehouseVerificationStatus"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepWaitForMarketToFinishReading"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.theSystemIsProcessing"),
      guidance: copy("review:auto.submissionReviewPresentation.theMarketIsWaitingForTheOptionalVerify"),
      diagnosticTone: "info",
    };
  }
  if (check.diagnostic_code) {
    const guidance = diagnosticGuidance()[check.diagnostic_code];
    if (guidance) return guidance;
  }
  if (check.execution_state === "queued" || check.execution_state === "running") {
    const previousConclusion = verificationConclusionLabel(check.conclusion);
    if (previousConclusion) {
      return {
        reviewTitle: copy("review:auto.submissionReviewPresentation.rereadingGithubVerificationStatus"),
        nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepWaitForMarketToReadThe"),
        progressActorLabel: copy("review:auto.submissionReviewPresentation.theSystemIsProcessing"),
        guidance: copy("review:auto.submissionReviewPresentation.marketIsReReadingTheCurrentCommitThe2", { value1: previousConclusion }),
        diagnosticTone: "info",
      };
    }
    return {
      reviewTitle: copy("review:auto.submissionReviewPresentation.readingGithubVerificationStatus"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepWaitForMarketToReadThe"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.theSystemIsProcessing"),
      guidance: copy("review:auto.submissionReviewPresentation.theMarketIsReadingTheGithubActionsVerification"),
      diagnosticTone: "info",
    };
  }
  if (check.conclusion === "passed") {
    return {
      reviewTitle: copy("review:auto.submissionReviewPresentation.githubActionsVerificationPassed"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepWaitForTheReviewer"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.waitingForReviewer"),
      guidance: copy("review:auto.submissionReviewPresentation.theGithubActionsVerificationEvidenceOfTheCurrent"),
      diagnosticTone: "info",
    };
  }
  if (check.conclusion === "failed") {
    return {
      reviewTitle: copy("review:auto.submissionReviewPresentation.githubActionsVerificationFailed"),
      nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepAuthorFixesValidationIssues"),
      progressActorLabel: copy("review:auto.submissionReviewPresentation.needYouToDealWith"),
      guidance: copy("review:auto.submissionReviewPresentation.pleaseFixThePlugInBasedOnThe"),
      diagnosticTone: "warning",
    };
  }
  return {
    reviewTitle: copy("review:auto.submissionReviewPresentation.waitingForGithubActionsVerification"),
    nextActorLabel: copy("review:auto.submissionReviewPresentation.nextStepReadTheWarehouseVerificationStatus"),
    progressActorLabel: copy("review:auto.submissionReviewPresentation.waitingForVerificationStatus"),
    guidance: copy("review:auto.submissionReviewPresentation.marketWillReadTheGithubActionsVerificationEvidence"),
    diagnosticTone: "info",
  };
}

export function presentVerificationCheck(check: VerificationCheckPresentationInput) {
  const verificationDegraded = isDegradedPluginVerification(check);
  const isActive = check.execution_state === "queued"
    || check.execution_state === "running";
  const previousConclusion = isActive
    ? verificationConclusionLabel(check.conclusion)
    : null;
  const currentConclusion = verificationConclusionLabel(check.conclusion);
  const attemptCount = check.attempt_count ?? 0;
  const maxAttempts = check.max_attempts ?? 0;
  const workflowDiscoverySummary = check.diagnostic_code === "workflow_not_run"
    && check.execution_state === "queued"
    && check.next_retry_at
    && attemptCount
    ? copy("review:auto.submissionReviewPresentation.waitingForOptionalVerifyCiValueValueTimes", { value1: attemptCount, value2: maxAttempts, value3: retryTimeLabel(check.next_retry_at) })
    : check.diagnostic_code === "workflow_not_run"
      && check.execution_state === "running"
      && attemptCount
      ? copy("review:auto.submissionReviewPresentation.theValueValueStatusReadingIsInProgress", { value1: attemptCount, value2: maxAttempts })
      : null;
  const retrySummary = check.execution_state === "queued" && check.next_retry_at && attemptCount
    ? copy("review:auto.submissionReviewPresentation.thePlatformWillAutomaticallyRetryInValueAnd", { value1: retryTimeLabel(check.next_retry_at), value2: attemptCount, value3: maxAttempts })
    : check.execution_state === "running" && attemptCount > 1
      ? copy("review:auto.submissionReviewPresentation.thePlatformIsUndergoingAutomaticRetryForThe", { value1: attemptCount, value2: maxAttempts })
      : null;
  const executionLabel = verificationDegraded
    ? copy("review:auto.submissionReviewPresentation.statusRead")
    : previousConclusion && check.execution_state === "queued"
      ? copy("review:auto.submissionReviewPresentation.queuedForReReading")
      : previousConclusion && check.execution_state === "running"
        ? copy("review:auto.submissionReviewPresentation.rereading")
    : check.execution_state === "queued"
    ? copy("review:auto.submissionReviewPresentation.queuing")
    : check.execution_state === "running"
      ? copy("review:auto.submissionReviewPresentation.running")
      : copy("review:auto.submissionReviewPresentation.idle");
  const conclusionLabel = verificationDegraded
    ? copy("review:auto.submissionReviewPresentation.notAutomaticallyVerified")
    : previousConclusion
      ? copy("review:auto.submissionReviewPresentation.lastTimeValue", { value1: previousConclusion })
      : currentConclusion ?? copy("review:auto.submissionReviewPresentation.noConclusionYet");
  const tone = verificationDegraded
    ? "warning"
    : check.execution_state === "queued" || check.execution_state === "running"
    ? "info"
    : check.conclusion === "passed"
      ? "success"
      : check.conclusion === "failed"
        ? "warning"
        : check.conclusion === "error" || check.conclusion === "stale"
          ? "danger"
          : "neutral";
  const guidance = verificationGuidance(check);
  const recheckSummary = previousConclusion
    ? copy("review:auto.submissionReviewPresentation.marketIsRereadingTheGithubActionsValidationStatus", { value1: previousConclusion })
    : null;
  const diagnosticSummary = check.diagnostic_message
    ? workflowDiscoverySummary
      ? [check.diagnostic_message, workflowDiscoverySummary].join("；")
      : guidance.appendRetrySummary
      ? [check.diagnostic_message, retrySummary].filter(Boolean).join("；")
      : check.diagnostic_message
    : workflowDiscoverySummary ?? retrySummary;

  return {
    label: check.check_id === "plugin.verify" ? copy("review:auto.reviewTimelinePresentation.githubActionsVerification") : copy("review:auto.submissionReviewPresentation.automaticCheck"),
    executionLabel,
    conclusionLabel,
    tone,
    reviewTitle: guidance.reviewTitle,
    nextActorLabel: guidance.nextActorLabel,
    progressActorLabel: guidance.progressActorLabel,
    guidance: guidance.guidance,
    actionSteps: guidance.actionSteps ?? [],
    workflowTemplate: guidance.showWorkflowTemplate
      ? standardVerifyWorkflow(check.plugin_id)
      : null,
    refreshRequiresRevision: guidance.refreshRequiresRevision ?? false,
    findingSummary: verificationRequiresRevision(check.diagnostic_code)
      ? copy("review:auto.submissionReviewPresentation.verificationContractExceptionNotCodeScanFailure")
      : copy("review:auto.submissionReviewPresentation.valueFound", { value1: check.finding_count }),
    diagnosticTone: guidance.diagnosticTone,
    refreshLabel: check.conclusion == null ? copy("review:auto.submissionReviewPresentation.readVerificationStatus") : copy("review:auto.submissionReviewPresentation.rereadVerificationStatus"),
    summary: diagnosticSummary ?? (isActive
      ? recheckSummary ?? copy("review:auto.submissionReviewPresentation.theMarketIsReadingTheGithubActionsVerification")
      : check.conclusion === "failed"
        ? copy("review:auto.submissionReviewPresentation.foundValueIssuesPleaseCheckTheDetailsBelow", { value1: check.finding_count })
        : check.conclusion === "error" || check.conclusion === "stale"
          ? copy("review:auto.submissionReviewPresentation.marketFailedToReadTheCredibleVerificationConclusion")
          : check.conclusion === "passed"
            ? copy("review:auto.submissionReviewPresentation.theCurrentCommitHasBeenVerifiedByGithub")
            : check.conclusion === "waived"
              ? copy("review:auto.submissionReviewPresentation.thisResultHasBeenExemptedByTheAuditor")
              : copy("review:auto.submissionReviewPresentation.verificationStatusHasNotBeenReadYetStandard")),
  } as const;
}

export function duplicateSubmissionTarget(error: unknown) {
  if (!(error instanceof ApiError) || error.status !== 409) {
    return null;
  }

  const detail = typeof error.detail === "object" && error.detail !== null
    ? error.detail as Record<string, unknown>
    : null;
  const detailId = typeof detail?.submission_id === "number" ? detail.submission_id : null;
  const message = typeof detail?.message === "string" ? detail.message : error.message;
  const compatibleId = message.match(/申请\s*#(\d+)/)?.[1];
  const submissionId = detailId ?? (compatibleId ? Number(compatibleId) : null);
  const isKnownConflict = detail?.code === "open_submission_exists"
    || /已有.*(?:开放|审核).*申请/.test(message);

  return isKnownConflict && submissionId
    ? { submissionId, message }
    : null;
}

export function submissionPreparationCopy() {
  return {
    intro: copy("review:auto.submissionReviewPresentation.prepareAPubliclyAccessibleGithubPluginRepositoryAfter"),
    requirements: [
      copy("review:auto.submissionReviewPresentation.theWarehouseNameNeedsToMatchNekoPlugin"),
      copy("review:auto.submissionReviewPresentation.theWarehouseRootDirectoryNeedsToHavePlugin"),
    ],
    localCheck: copy("review:auto.submissionReviewPresentation.itIsRecommendedToRunUvRunNeko"),
    afterSubmitIntro: copy("review:auto.submissionReviewPresentation.theSystemWillAutomaticallyCheckFirstAndThen"),
    afterSubmit: [
      {
        title: copy("review:auto.submissionReviewPresentation.confirmSubmission"),
        description: copy("review:auto.submissionReviewPresentation.recordThePlugInCodeAndDisplayInformation"),
      },
      {
        title: copy("review:auto.submissionReviewPresentation.automaticallyCheckPlugins"),
        description: copy("review:auto.submissionReviewPresentation.checkPlugInStructureCodeSpecificationsAndPackaging"),
      },
      {
        title: copy("review:auto.submissionReviewPresentation.auditorConfirms"),
        description: copy("review:auto.submissionReviewPresentation.theContentThatNeedsToBeModifiedWill"),
      },
      {
        title: copy("review:auto.submissionReviewPresentation.releaseAfterApproval"),
        description: copy("review:auto.submissionReviewPresentation.followThePromptsOnThePageToCreate"),
      },
    ],
  } as const;
}
