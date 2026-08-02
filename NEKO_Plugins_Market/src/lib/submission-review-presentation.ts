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
    diagnostic_code?: string | null;
  }
) {
  const acceptsVerificationDiagnostic = progress.phase === "checking"
    || progress.phase === "author_action"
    || progress.phase === "system_attention";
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
      return "请确认插件仓库 Verify CI 已运行且对应当前 commit，然后在下方点击读取验证状态。";
    }
    if (progress.phase === "author_action") {
      return "请按下方检查项修复代码并 push 新 commit，然后在本申请中提交更新；不要重新创建申请。";
    }
    if (progress.phase === "system_attention") {
      return "验证状态异常时无需盲目修改代码；请按下方 GitHub Actions 验证卡片标注的责任归属处理。";
    }
    if (progress.phase === "checking") {
      return "Market 正在读取当前 commit 的 GitHub Actions 验证状态，你暂时无需操作。";
    }
    if (progress.phase === "awaiting_human") {
      return "GitHub Actions 验证已通过，正在等待审核员接手人工审核。";
    }
    if (progress.phase === "human_review") {
      return progress.next_actor === "author"
        ? "请处理人工审核意见，完成后在本申请中提交更新。"
        : "审核员正在处理当前申请，请留意后续意见。";
    }
    return progress.description;
  })();

  return {
    title: diagnostic?.reviewTitle
      ?? (awaitsInitialVerificationRead ? "等待读取 GitHub Actions 验证" : progress.title),
    description: diagnostic?.guidance
      ?? (awaitsInitialVerificationRead
        ? "当前 commit 尚无可信 GitHub Actions 验证结论。"
        : progress.description),
    actorLabel: diagnostic?.progressActorLabel
      ?? (awaitsInitialVerificationRead
        ? "需要你确认"
        : progress.phase === "system_attention"
          ? "需要平台处理"
          : actorLabels[progress.next_actor]),
    action: diagnostic?.requiresNewSnapshot || progress.phase === "author_action" || (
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
  if (Number.isNaN(parsed.getTime())) return "稍后";
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

type VerificationGuidance = {
  reviewTitle: string;
  nextActorLabel: string;
  progressActorLabel: string;
  guidance: string;
  diagnosticTone: "info" | "warning" | "danger";
  requiresNewSnapshot?: boolean;
  appendRetrySummary?: boolean;
};

const diagnosticGuidance: Record<string, VerificationGuidance> = {
  workflow_missing: {
      reviewTitle: "等待作者配置 GitHub Actions",
      nextActorLabel: "下一步：作者配置仓库 Workflow",
      progressActorLabel: "需要你处理",
      guidance: "请在插件仓库添加 .github/workflows/verify.yml，push 新 commit，并更新当前申请快照；等待该 commit 的 Verify CI 完成后，再读取验证状态。",
      diagnosticTone: "danger",
      requiresNewSnapshot: true,
  },
  workflow_disabled: {
      reviewTitle: "等待作者启用 GitHub Actions",
      nextActorLabel: "下一步：作者启用仓库 Workflow",
      progressActorLabel: "需要你处理",
      guidance: "请到插件仓库的 Actions 页面启用 Verify CI，运行完成后再读取验证结果。",
      diagnosticTone: "danger",
  },
  workflow_not_run: {
      reviewTitle: "等待插件仓库运行 Verify CI",
      nextActorLabel: "下一步：作者运行仓库 Verify CI",
      progressActorLabel: "需要你处理",
      guidance: "请为当前 commit 推送或手动运行 Verify CI；Market 只读取结果，不会代替仓库触发 Workflow。",
      diagnosticTone: "danger",
  },
  workflow_running: {
      reviewTitle: "插件仓库 Verify CI 运行中",
      nextActorLabel: "下一步：等待插件仓库 Verify CI",
      progressActorLabel: "验证运行中",
      guidance: "验证实际运行在插件仓库中，Market 会等待并读取可信结果。",
      diagnosticTone: "info",
  },
  workflow_failed: {
      reviewTitle: "GitHub Actions 验证未通过",
      nextActorLabel: "下一步：作者查看日志并修复",
      progressActorLabel: "需要你处理",
      guidance: "请打开 GitHub Actions 运行日志定位问题，修复后提交新的 commit 并更新本申请。",
      diagnosticTone: "warning",
  },
  github_rate_limited: {
      reviewTitle: "Market 正在处理 GitHub 验证状态",
      nextActorLabel: "下一步：Market 自动重试",
      progressActorLabel: "需要 Market 处理",
      guidance: "这是 Market 读取 GitHub 状态时的临时问题，你无需修改插件代码。",
      diagnosticTone: "info",
      appendRetrySummary: true,
  },
  github_unavailable: {
      reviewTitle: "Market 正在处理 GitHub 验证状态",
      nextActorLabel: "下一步：Market 自动重试",
      progressActorLabel: "需要 Market 处理",
      guidance: "这是 Market 读取 GitHub 状态时的临时问题，你无需修改插件代码。",
      diagnosticTone: "info",
      appendRetrySummary: true,
  },
  github_request_rejected: {
      reviewTitle: "GitHub 仓库访问被拒绝",
      nextActorLabel: "下一步：确认仓库访问状态",
      progressActorLabel: "需要确认仓库访问",
      guidance: "请确认仓库可访问且 Actions 已启用；若设置无误，请联系 Market 管理员检查 GitHub 权限。",
      diagnosticTone: "danger",
  },
  verification_error: {
      reviewTitle: "GitHub 验证状态异常",
      nextActorLabel: "下一步：Market 管理员处理",
      progressActorLabel: "需要 Market 处理",
      guidance: "Market 未能读取可信验证结论，你无需盲目修改插件代码。",
      diagnosticTone: "danger",
  },
};

function verificationGuidance(check: VerificationCheckPresentationInput): VerificationGuidance {
  if (check.diagnostic_code && diagnosticGuidance[check.diagnostic_code]) {
    return diagnosticGuidance[check.diagnostic_code];
  }
  if (check.execution_state === "queued" || check.execution_state === "running") {
    return {
      reviewTitle: "正在读取 GitHub 验证状态",
      nextActorLabel: "下一步：等待 Market 读取结果",
      progressActorLabel: "系统处理中",
      guidance: "Market 正在读取当前 commit 的 GitHub Actions 验证状态，你暂时无需操作。",
      diagnosticTone: "info",
    };
  }
  if (check.conclusion === "passed") {
    return {
      reviewTitle: "GitHub Actions 验证已通过",
      nextActorLabel: "下一步：等待审核员",
      progressActorLabel: "等待审核员",
      guidance: "当前 commit 的 GitHub Actions 验证证据已通过校验。",
      diagnosticTone: "info",
    };
  }
  if (check.conclusion === "failed") {
    return {
      reviewTitle: "GitHub Actions 验证未通过",
      nextActorLabel: "下一步：作者修复验证问题",
      progressActorLabel: "需要你处理",
      guidance: "请根据验证发现修复插件，提交新的 commit 后更新本申请。",
      diagnosticTone: "warning",
    };
  }
  return {
    reviewTitle: "等待 GitHub Actions 验证",
    nextActorLabel: "下一步：读取仓库验证状态",
    progressActorLabel: "等待验证状态",
    guidance: "Market 将读取插件仓库为当前 commit 生成的 GitHub Actions 验证证据。",
    diagnosticTone: "info",
  };
}

export function presentVerificationCheck(check: VerificationCheckPresentationInput) {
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
  const guidance = verificationGuidance(check);
  const diagnosticSummary = check.diagnostic_message
    ? guidance.appendRetrySummary
      ? [check.diagnostic_message, retrySummary].filter(Boolean).join("；")
      : check.diagnostic_message
    : retrySummary;

  return {
    label: check.check_id === "plugin.verify" ? "GitHub Actions 验证" : "自动检查",
    executionLabel,
    conclusionLabel,
    tone,
    reviewTitle: guidance.reviewTitle,
    nextActorLabel: guidance.nextActorLabel,
    progressActorLabel: guidance.progressActorLabel,
    guidance: guidance.guidance,
    diagnosticTone: guidance.diagnosticTone,
    refreshLabel: check.conclusion == null ? "读取验证状态" : "重新读取验证状态",
    summary: diagnosticSummary ?? (check.execution_state === "queued" || check.execution_state === "running"
      ? "Market 正在读取当前 commit 的 GitHub Actions 验证状态，你暂时无需操作。"
      : check.conclusion === "failed"
        ? `发现 ${check.finding_count} 项问题，请查看下方明细并提交修复后的 commit。`
        : check.conclusion === "error" || check.conclusion === "stale"
          ? "Market 未能读取可信验证结论，请按责任提示处理，无需盲目修改代码。"
          : check.conclusion === "passed"
            ? "当前 commit 已通过 GitHub Actions 验证。"
            : check.conclusion === "waived"
              ? "该结果已由审核员记录理由后豁免，原检查结果仍保留。"
              : "尚无可信验证结论。请先确认插件仓库 Verify CI 已运行，且对应当前 commit，再点击读取验证状态。"),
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
