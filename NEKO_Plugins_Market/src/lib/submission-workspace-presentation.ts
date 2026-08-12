import { copy } from "../i18n/index.js";
import { presentReviewTimelineItem } from "./review-timeline-presentation.js";
import type {
  ReviewTimelineActorRole,
  ReviewTimelineItem,
  ReviewTimelineKind,
} from "../services/reviewTimeline.js";

export type SubmissionActivityPreset = "important" | "mine" | "system" | "all";
export type SubmissionFeedbackMode =
  "current" | "awaiting_recheck" | "resolved" | "historical" | "all";

export interface SubmissionActivityGroup {
  id: string;
  importance: "important" | "technical";
  kind: ReviewTimelineKind;
  actor_role: ReviewTimelineActorRole;
  started_at: string;
  ended_at: string;
  raw_count: number;
  items: ReviewTimelineItem[];
}

interface SubmissionCheckFilterItem {
  check_id: string;
  label: string;
  conclusion: "passed" | "failed" | "error" | "waived" | "stale" | null;
  diagnostic_message?: string | null;
  search_text?: string | null;
}

interface SubmissionFeedbackFilterItem {
  id: number;
  body: string;
  target_ref?: string | null;
  is_resolved: boolean;
  is_current_action: boolean;
  disposition:
    "current_action" | "awaiting_recheck" | "resolved" | "historical";
  search_text?: string | null;
}

const activityKindOrder: Record<ReviewTimelineKind, number> = {
  draft_created: 10,
  revision_created: 20,
  submitted: 30,
  check_queued: 40,
  check_started: 50,
  check_completed: 60,
  check_failed: 60,
  review_started: 70,
  commented: 80,
  comment_updated: 81,
  comment_resolved: 82,
  comment_reopened: 83,
  waiver_created: 90,
  waiver_revoked: 91,
  approved: 100,
  rejected: 100,
  closed: 100,
  reopened: 100,
  withdrawn: 100,
};

const collapsibleActivityKinds = new Set<ReviewTimelineKind>([
  "check_queued",
  "check_started",
  "check_completed",
  "check_failed",
]);

function compareActivityItems(a: ReviewTimelineItem, b: ReviewTimelineItem) {
  const timeDifference = Date.parse(a.occurred_at) - Date.parse(b.occurred_at);
  if (timeDifference) return timeDifference;
  const kindDifference = activityKindOrder[a.kind] - activityKindOrder[b.kind];
  if (kindDifference) return kindDifference;
  return a.id.localeCompare(b.id);
}

function groupSubmissionActivityItems(
  items: ReviewTimelineItem[],
): SubmissionActivityGroup[] {
  const ordered = [
    ...new Map(items.map((item) => [item.id, item])).values(),
  ].sort(compareActivityItems);
  const groupedItems: ReviewTimelineItem[][] = [];
  const activeSegments = new Map<
    string,
    { resultSignature: string; groupIndex: number }
  >();
  for (const item of ordered) {
    if (!collapsibleActivityKinds.has(item.kind)) {
      groupedItems.push([item]);
      continue;
    }
    const streamKey = JSON.stringify([
      item.kind,
      item.snapshot_id ?? null,
      item.check_id ?? null,
      item.actor_role,
      item.next_actor ?? null,
    ]);
    const resultSignature = JSON.stringify([
      item.outcome ?? null,
      item.finding_count ?? null,
    ]);
    const active = activeSegments.get(streamKey);
    if (active?.resultSignature === resultSignature) {
      groupedItems[active.groupIndex].push(item);
      continue;
    }
    groupedItems.push([item]);
    activeSegments.set(streamKey, {
      resultSignature,
      groupIndex: groupedItems.length - 1,
    });
  }
  return groupedItems
    .map((groupItems) => {
      const oldest = groupItems[0];
      const newest = groupItems[groupItems.length - 1];
      return {
        id:
          groupItems.length > 1 ? `group:${oldest.id}:${newest.id}` : newest.id,
        importance:
          newest.kind === "check_queued" || newest.kind === "check_started"
            ? ("technical" as const)
            : ("important" as const),
        kind: newest.kind,
        actor_role: newest.actor_role,
        started_at: oldest.occurred_at,
        ended_at: newest.occurred_at,
        raw_count: groupItems.length,
        items: groupItems,
      };
    })
    .sort(
      (a, b) =>
        Date.parse(b.ended_at) - Date.parse(a.ended_at) ||
        b.id.localeCompare(a.id),
    );
}

export function mergeSubmissionActivityGroups(
  current: SubmissionActivityGroup[],
  older: SubmissionActivityGroup[],
): SubmissionActivityGroup[] {
  return groupSubmissionActivityItems(
    [...current, ...older].flatMap((group) => group.items),
  );
}

function normalizedQuery(value: string) {
  return value.trim().toLowerCase();
}

export function filterSubmissionActivityGroups<
  T extends SubmissionActivityGroup,
>(
  groups: T[],
  options: { preset: SubmissionActivityPreset; query: string },
): T[] {
  const query = normalizedQuery(options.query);
  return groups.filter((group) => {
    const matchesPreset =
      options.preset === "all" ||
      (options.preset === "important" && group.importance === "important") ||
      (options.preset === "mine" &&
        (group.actor_role === "author" ||
          group.items.some((item) => item.next_actor === "author"))) ||
      (options.preset === "system" && group.actor_role === "system");
    if (!matchesPreset) return false;
    if (!query) return true;
    const itemText = group.items
      .map((item) => {
        const presentation = presentReviewTimelineItem(item);
        return [
          item.id,
          item.kind,
          item.check_id,
          item.outcome,
          item.detail,
          presentation.title,
          presentation.description,
          JSON.stringify(item.metadata),
        ]
          .filter(Boolean)
          .join(" ");
      })
      .join(" ");
    return `${group.id} ${group.kind} ${itemText}`
      .toLowerCase()
      .includes(query);
  });
}

export function filterSubmissionChecks<T extends SubmissionCheckFilterItem>(
  checks: T[],
  options: { mode: "attention" | "all"; query: string },
): T[] {
  const query = normalizedQuery(options.query);
  return checks.filter((check) => {
    const needsAttention =
      check.conclusion !== "passed" && check.conclusion !== "waived";
    if (options.mode === "attention" && !needsAttention) return false;
    if (!query) return true;
    return `${check.check_id} ${check.label} ${check.diagnostic_message ?? ""} ${check.search_text ?? ""}`
      .toLowerCase()
      .includes(query);
  });
}

export function filterSubmissionFeedback<
  T extends SubmissionFeedbackFilterItem,
>(
  feedback: T[],
  options: { mode: SubmissionFeedbackMode; query: string },
): T[] {
  const query = normalizedQuery(options.query);
  return feedback.filter((item) => {
    if (options.mode === "current" && item.disposition !== "current_action")
      return false;
    if (
      options.mode !== "current" &&
      options.mode !== "all" &&
      item.disposition !== options.mode
    )
      return false;
    if (!query) return true;
    return `${item.body} ${item.target_ref ?? ""} ${item.search_text ?? ""}`
      .toLowerCase()
      .includes(query);
  });
}

export function validateSubmissionRevisionDraft(input: {
  note: string;
  resolvedCommit: string;
  currentCommit?: string | null;
  submittedRef: string;
  currentRef?: string | null;
  metadataChanged: boolean;
}): { canSubmit: boolean; issues: string[] } {
  const note = input.note.trim();
  const resolvedCommit = input.resolvedCommit.trim();
  const currentCommit = input.currentCommit?.trim().toLocaleLowerCase() ?? "";
  const refChanged =
    input.submittedRef.trim() !== (input.currentRef?.trim() ?? "");
  const commitChanged = resolvedCommit.toLocaleLowerCase() !== currentCommit;
  const codeTargetChanged = refChanged || commitChanged;
  const issues: string[] = [];
  if (!note) issues.push(copy("submission:auto.submissionWorkspacePresentation.pleaseDescribeTheContentOfThisRepair"));
  if (codeTargetChanged && !/^[0-9a-f]{40}$/i.test(resolvedCommit)) {
    issues.push(copy("submission:auto.submissionWorkspacePresentation.pleaseEnterTheComplete40DigitCommitSha"));
  }
  if (!codeTargetChanged && !input.metadataChanged)
    issues.push(copy("submission:auto.submissionWorkspacePresentation.pleaseAtLeastModifyTheCodeTargetOr"));
  return { canSubmit: issues.length === 0, issues };
}
