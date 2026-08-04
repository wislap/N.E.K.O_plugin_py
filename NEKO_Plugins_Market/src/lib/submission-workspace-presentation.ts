import { presentReviewTimelineItem } from "./review-timeline-presentation.js";
import type {
  ReviewTimelineActorRole,
  ReviewTimelineItem,
  ReviewTimelineKind,
} from "../services/reviewTimeline.js";

export type SubmissionActivityPreset = "important" | "mine" | "system" | "all";
export type SubmissionFeedbackMode = "current" | "history" | "all";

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
  search_text?: string | null;
}

function normalizedQuery(value: string) {
  return value.trim().toLocaleLowerCase("zh-CN");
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
      .toLocaleLowerCase("zh-CN")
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
      .toLocaleLowerCase("zh-CN")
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
    if (options.mode === "current" && !item.is_current_action) return false;
    if (options.mode === "history" && item.is_current_action) return false;
    if (!query) return true;
    return `${item.body} ${item.target_ref ?? ""} ${item.search_text ?? ""}`
      .toLocaleLowerCase("zh-CN")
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
  if (!note) issues.push("请说明本次修复内容");
  if (codeTargetChanged && !/^[0-9a-f]{40}$/i.test(resolvedCommit)) {
    issues.push("请输入完整的 40 位 commit SHA");
  }
  if (!codeTargetChanged && !input.metadataChanged)
    issues.push("请至少修改代码目标或投稿信息");
  return { canSubmit: issues.length === 0, issues };
}
