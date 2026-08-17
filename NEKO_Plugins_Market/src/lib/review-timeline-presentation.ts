import { copy, currentLocale, type MarketLocale } from "../i18n/index.js";
import type {
  ReviewTimelineActorRole,
  ReviewTimelineItem,
  ReviewTimelineNextActor,
} from "../services/reviewTimeline.js";

export type ReviewTimelineTone = "neutral" | "info" | "success" | "warning" | "danger";

export interface ReviewTimelinePresentation {
  title: string;
  description: string | null;
  actorLabel: string;
  nextActorLabel: string | null;
  tone: ReviewTimelineTone;
}

function actorLabel(role: ReviewTimelineActorRole) {
  return {
    author: copy("review:auto.reviewTimelinePresentation.contributor"),
    reviewer: copy("review:auto.reviewTimelinePresentation.auditor"),
    system: copy("review:auto.reviewTimelinePresentation.system"),
  }[role];
}

function nextActorLabel(role: ReviewTimelineNextActor) {
  return {
    author: copy("review:auto.reviewTimelinePresentation.theNextStepIsHandledByTheContributor"),
    reviewer: copy("review:auto.reviewTimelinePresentation.theNextStepIsHandledByTheAuditor"),
    system: copy("review:auto.reviewTimelinePresentation.theNextStepIsHandledByTheSystem"),
    none: copy("review:auto.reviewTimelinePresentation.processHasEnded"),
  }[role];
}

function checkCompletedPresentation(item: ReviewTimelineItem): ReviewTimelinePresentation {
  const checkLabel = reviewTimelineCheckLabel(item);
  const findingDescription = typeof item.finding_count === "number"
    ? copy("review:auto.reviewTimelinePresentation.valueInspectionIssuesFound", { value1: item.finding_count })
    : null;
  if (item.outcome === "passed") {
    return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valuePassed", { value1: checkLabel }), findingDescription, "success");
  }
  if (item.outcome === "failed") {
    return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueFailed", { value1: checkLabel }), findingDescription, "danger");
  }
  if (item.outcome === "error") {
    return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueException", { value1: checkLabel }), item.detail ?? copy("review:auto.reviewTimelinePresentation.theExaminationYieldedNoCredibleConclusions"), "warning");
  }
  return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueComplete", { value1: checkLabel }), findingDescription, "info");
}

function reviewTimelineCheckLabel(item: ReviewTimelineItem) {
  if (item.check_id === "plugin.verify") return copy("review:auto.reviewTimelinePresentation.githubActionsVerification");
  if (item.check_id === "python.ruff") return copy("review:auto.reviewTimelinePresentation.historicalRuffCheck");
  return copy("review:auto.reviewTimelinePresentation.automaticVerification");
}

function basePresentation(
  item: ReviewTimelineItem,
  title: string,
  description: string | null,
  tone: ReviewTimelineTone
): ReviewTimelinePresentation {
  return {
    title,
    description,
    actorLabel: actorLabel(item.actor_role),
    nextActorLabel: item.next_actor ? nextActorLabel(item.next_actor) : null,
    tone,
  };
}

export function presentReviewTimelineItem(item: ReviewTimelineItem): ReviewTimelinePresentation {
  switch (item.kind) {
    case "draft_created":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.createADraftApplication"), null, "neutral");
    case "revision_created": {
      const revision = item.metadata.revision_number;
      return basePresentation(
        item,
        copy("review:auto.reviewTimelinePresentation.submitANewRevision"),
        typeof revision === "number"
          ? copy("review:auto.reviewTimelinePresentation.revisionValue", { value1: revision })
          : null,
        "info"
      );
    }
    case "submitted":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.submitAPlugInRequest"), copy("review:auto.reviewTimelinePresentation.theApplicationHasEnteredTheReviewQueue"), "info");
    case "check_queued":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueQueued", { value1: reviewTimelineCheckLabel(item) }), null, "info");
    case "check_started":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueStartReading", { value1: reviewTimelineCheckLabel(item) }), null, "info");
    case "check_completed":
      return checkCompletedPresentation(item);
    case "check_failed":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueReadFailed", { value1: reviewTimelineCheckLabel(item) }), item.detail ?? copy("review:auto.reviewTimelinePresentation.marketFailedToReadVerificationStatus"), "warning");
    case "review_started":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.auditorTakesOverManualReview"), null, "info");
    case "commented":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.addManualReviewComments"), null, "warning");
    case "comment_updated":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.updateManualReviewComments"), null, "neutral");
    case "comment_resolved":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.reviewCommentsHaveBeenResolved"), null, "success");
    case "comment_reopened":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.reopenReviewComments"), null, "warning");
    case "waiver_created":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueResultExempted", { value1: reviewTimelineCheckLabel(item) }), item.detail ?? null, "warning");
    case "waiver_revoked":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.valueResultExemptionRevoked", { value1: reviewTimelineCheckLabel(item) }), null, "warning");
    case "approved":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.plugInApplicationHasBeenApproved"), item.detail ?? null, "success");
    case "rejected":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.plugInApplicationFailed"), item.detail ?? null, "danger");
    case "closed":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.reviewIsClosed"), item.detail ?? null, "neutral");
    case "reopened":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.reviewHasBeenReopened"), null, "info");
    case "withdrawn":
      return basePresentation(item, copy("review:auto.reviewTimelinePresentation.contributorWithdrawsApplication"), item.detail ?? null, "neutral");
  }
}

export function formatReviewTimelineOccurredAt(
  value: string,
  options: { locale?: MarketLocale; timeZone?: string } = {}
) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const parts = new Intl.DateTimeFormat(options.locale ?? currentLocale(), {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZone: options.timeZone,
  }).formatToParts(date);
  const part = (type: Intl.DateTimeFormatPartTypes) => (
    parts.find((candidate) => candidate.type === type)?.value ?? ""
  );
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}:${part("second")}`;
}
