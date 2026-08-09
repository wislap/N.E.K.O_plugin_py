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
    return { label: "已通过", description: "审核通过并结束归档", tone: "success" as const };
  }
  if (kind === "rejected") {
    return { label: "已拒绝", description: "审核拒绝并结束归档", tone: "danger" as const };
  }
  if (kind === "author_withdrawn") {
    return { label: "开发者撤回", description: "开发者主动结束了这次申请", tone: "neutral" as const };
  }
  if (kind === "reviewer_closed") {
    return {
      label: "审核员关闭",
      description: "审核员未作通过或拒绝结论并关闭了申请",
      tone: "warning" as const,
    };
  }
  if (kind === "superseded") {
    return { label: "已被新申请替代", description: "后续申请取代了这次审核", tone: "neutral" as const };
  }
  return { label: "关闭来源未知", description: "旧记录未保存明确的关闭来源", tone: "warning" as const };
}
