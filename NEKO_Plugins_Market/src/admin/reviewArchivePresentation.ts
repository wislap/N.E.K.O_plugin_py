import { copy } from "../i18n/index.js";
import type { ReviewDecision, ReviewTerminalKind } from "./reviewTerminalState.js";

export type { ReviewTerminalKind } from "./reviewTerminalState.js";

export function resolvedReviewTerminalKind(
  terminalKind: ReviewTerminalKind | null | undefined,
  decision: ReviewDecision | null | undefined,
): ReviewTerminalKind {
  if (terminalKind) return terminalKind;
  if (decision === "approved" || decision === "rejected" || decision === "superseded") {
    return decision;
  }
  return "unknown";
}

export function reviewTerminalPresentation(
  terminalKind: ReviewTerminalKind | null | undefined,
  decision: ReviewDecision | null | undefined,
) {
  const kind = resolvedReviewTerminalKind(terminalKind, decision);
  if (kind === "approved") {
    return { label: copy("admin:auto.reviewArchivePresentation.passed"), description: copy("admin:auto.reviewArchivePresentation.approvedAndArchived"), tone: "success" as const };
  }
  if (kind === "rejected") {
    return { label: copy("admin:auto.reviewArchivePresentation.rejected"), description: copy("admin:auto.reviewArchivePresentation.reviewRejectionAndCloseArchiving"), tone: "danger" as const };
  }
  if (kind === "author_withdrawn") {
    return { label: copy("admin:auto.reviewArchivePresentation.developerWithdraws"), description: copy("admin:auto.reviewArchivePresentation.theDeveloperTookTheInitiativeToEndThe"), tone: "neutral" as const };
  }
  if (kind === "reviewer_closed") {
    return {
      label: copy("admin:auto.reviewArchivePresentation.auditorClosed"),
      description: copy("admin:auto.reviewArchivePresentation.theReviewerDidNotMakeAPassOr"),
      tone: "warning" as const,
    };
  }
  if (kind === "superseded") {
    return { label: copy("admin:auto.reviewArchivePresentation.hasBeenReplacedByANewApplication"), description: copy("admin:auto.reviewArchivePresentation.subsequentApplicationsSupersedeThisReview"), tone: "neutral" as const };
  }
  return { label: copy("admin:auto.reviewArchivePresentation.closeSourceUnknown"), description: copy("admin:auto.reviewArchivePresentation.oldRecordsDidNotSaveClearSourceOf"), tone: "warning" as const };
}
