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

interface SubmissionReviewCheckPresentationInput {
  execution_state: "idle" | "queued" | "running";
  conclusion: "passed" | "failed" | "error" | "waived" | "stale" | null;
  finding_count: number;
  attempt_count?: number;
  max_attempts?: number;
  next_retry_at?: string | null;
  diagnostic_code?: string | null;
  diagnostic_message?: string | null;
}

const actorLabels: Record<SubmissionReviewProgress["next_actor"], string> = {
  author: "需要你处理",
  system: "系统处理中",
  reviewer: "等待审核员",
  none: "无需处理",
};

export function presentSubmissionReviewProgress(
  progress: SubmissionReviewProgress & {
    finding_count?: number;
    findings?: SubmissionReviewFinding[];
  }
) {
  const guidance = (() => {
    if (progress.phase === "author_action") {
      return "请按下方检查项修复代码并 push 新 commit，然后在本申请中提交更新；不要重新创建申请。";
    }
    if (progress.phase === "system_attention") {
      return "这是平台检查异常，你无需盲目修改代码。管理员会重新运行检查；持续失败时请联系管理员。";
    }
    if (progress.phase === "checking") {
      return "系统正在检查当前 commit，你暂时无需操作。";
    }
    if (progress.phase === "awaiting_human") {
      return "自动检查已通过，正在等待审核员接手人工审核。";
    }
    if (progress.phase === "human_review") {
      return progress.next_actor === "author"
        ? "请处理人工审核意见，完成后在本申请中提交更新。"
        : "审核员正在处理当前申请，请留意后续意见。";
    }
    return progress.description;
  })();

  return {
    actorLabel: progress.phase === "system_attention"
      ? "需要平台处理"
      : actorLabels[progress.next_actor],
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

function retryTimeLabel(value: string) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "稍后";
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function presentAuthorReviewCheck(check: SubmissionReviewCheckPresentationInput) {
  const attemptCount = check.attempt_count ?? 0;
  const maxAttempts = check.max_attempts ?? 0;
  const retrySummary = check.execution_state === "queued" && check.next_retry_at && attemptCount
    ? `平台将在 ${retryTimeLabel(check.next_retry_at)} 自动重试，已尝试 ${attemptCount}/${maxAttempts}；这属于平台运行问题，你无需修改代码。`
    : check.execution_state === "running" && attemptCount > 1
      ? `平台正在进行第 ${attemptCount}/${maxAttempts} 次自动重试，你暂时无需操作。`
      : null;
  const executionLabel = check.execution_state === "queued"
    ? "排队中"
    : check.execution_state === "running"
      ? "运行中"
      : "空闲";
  const conclusionLabel = check.conclusion === "passed"
    ? "通过"
    : check.conclusion === "failed"
      ? "未通过"
      : check.conclusion === "error"
        ? "运行异常"
        : check.conclusion === "waived"
          ? "已豁免"
          : check.conclusion === "stale"
            ? "结果已过期"
            : "尚无结论";
  const tone = check.execution_state === "queued" || check.execution_state === "running"
    ? "info"
    : check.conclusion === "passed"
      ? "success"
      : check.conclusion === "failed"
        ? "warning"
        : check.conclusion === "error" || check.conclusion === "stale"
          ? "danger"
          : "neutral";

  return {
    executionLabel,
    conclusionLabel,
    tone,
    summary: retrySummary ?? check.diagnostic_message ?? (check.execution_state === "queued" || check.execution_state === "running"
      ? "平台正在检查当前 commit，你暂时无需操作。"
      : check.conclusion === "failed"
        ? `发现 ${check.finding_count} 项问题，请查看下方明细并提交修复后的 commit。`
        : check.conclusion === "error" || check.conclusion === "stale"
          ? "平台检查未正常完成，无需盲目修改代码，等待管理员处理。"
          : check.conclusion === "passed"
            ? "当前 commit 已通过这项自动检查。"
            : check.conclusion === "waived"
              ? "该结果已由审核员记录理由后豁免，原检查结果仍保留。"
              : "这项检查尚未运行，等待管理员触发。"),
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

export const submissionPreparationCopy = {
  beforeReview: "提交前运行 neko-plugin check --release，并确认 Verify CI 通过。",
  afterApproval: "审核通过后再推送 v* tag，由 release.yml 运行 --market-release，生成 .neko-plugin Release asset。",
} as const;
