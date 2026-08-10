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

const actorLabels: Record<SubmissionReviewProgress["next_actor"], string> = {
  author: "需要你处理",
  system: "系统处理中",
  reviewer: "等待审核员",
  none: "无需处理",
};

const degradedVerificationDiagnostics = new Set([
  "workflow_missing",
  "workflow_disabled",
  "workflow_not_run",
]);

function verificationConclusionLabel(
  conclusion: VerificationCheckPresentationInput["conclusion"],
) {
  if (conclusion === "passed") return "通过";
  if (conclusion === "failed") return "未通过";
  if (conclusion === "error") return "运行异常";
  if (conclusion === "waived") return "已豁免";
  if (conclusion === "stale") return "结果已过期";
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
      return "标准 Verify CI 是可选增强。请在下方读取当前 commit 的验证状态；若仓库未接入或没有运行结果，申请会降级为人工审核。";
    }
    if (progress.phase === "author_action") {
      return "请按下方检查项修复代码并 push 新 commit，然后在本申请中提交更新；不要重新创建申请。";
    }
    if (progress.phase === "system_attention") {
      return "验证状态异常时无需盲目修改代码；请按下方 GitHub Actions 验证卡片标注的责任归属处理。";
    }
    if (isRechecking) {
      return `Market 正在重新读取当前 commit 的 GitHub Actions 验证状态；上次结果为${previousConclusion}，读取完成前会继续保留。你无需重复点击。`;
    }
    if (progress.phase === "checking") {
      return "Market 正在读取当前 commit 的 GitHub Actions 验证状态，你暂时无需操作。";
    }
    if (progress.phase === "awaiting_human") {
      return "GitHub Actions 验证已通过，正在等待审核员接手人工审核。";
    }
    if (progress.phase === "degraded_review") {
      return "当前申请没有标准 GitHub Actions 验证背书，将由审核员继续人工核对。";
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
      ?? (awaitsInitialVerificationRead
        ? "等待读取仓库验证状态"
        : isRechecking
          ? "正在重新读取 GitHub 验证状态"
          : progress.title),
    description: diagnostic?.guidance
      ?? (awaitsInitialVerificationRead
        ? "当前 commit 尚未读取验证状态；标准 GitHub Actions 不是投稿前提。"
        : isRechecking
          ? `Market 正在重新读取当前 commit；上次${previousConclusion}结果暂时保留。`
          : progress.description),
    actorLabel: diagnostic?.progressActorLabel
      ?? (awaitsInitialVerificationRead
        ? "等待状态读取"
        : progress.phase === "system_attention"
          ? "需要平台处理"
          : actorLabels[progress.next_actor]),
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
  if (Number.isNaN(parsed.getTime())) return "稍后";
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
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

const diagnosticGuidance: Record<string, VerificationGuidance> = {
  workflow_missing: {
      reviewTitle: "未接入标准 GitHub Actions",
      nextActorLabel: "下一步：审核员人工审核",
      progressActorLabel: "等待审核员",
      guidance: "标准 Verify CI 不是强制要求；当前申请将降级为人工审核，不具备 GitHub Actions 验证背书。作者后续仍可选择接入标准 Workflow。",
      diagnosticTone: "warning",
  },
  workflow_disabled: {
      reviewTitle: "标准 GitHub Actions 未启用",
      nextActorLabel: "下一步：审核员人工审核",
      progressActorLabel: "等待审核员",
      guidance: "标准 Verify CI 不是强制要求；当前申请将降级为人工审核，不具备 GitHub Actions 验证背书。作者后续仍可选择启用标准 Workflow。",
      diagnosticTone: "warning",
  },
  workflow_not_run: {
      reviewTitle: "当前 commit 未运行标准 GitHub Actions",
      nextActorLabel: "下一步：审核员人工审核",
      progressActorLabel: "等待审核员",
      guidance: "标准 Verify CI 不是强制要求；读取等待结束后，当前申请将降级为人工审核，不具备 GitHub Actions 验证背书。作者仍可选择运行 Workflow 获得增强验证。",
      diagnosticTone: "warning",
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
      actionSteps: [
        "打开本次 Actions 运行，找到第一个失败步骤",
        "修复 Ruff、依赖同步或 Release check 报告的问题",
        "push 新 commit，并在本申请提交绑定新 commit 的 Revision",
      ],
  },
  workflow_not_standard: {
      reviewTitle: "Actions 已运行，但不是 Market 标准验证",
      nextActorLabel: "下一步：作者接入标准验证 job",
      progressActorLabel: "需要你处理",
      guidance: "当前 Actions 已运行，但它没有调用 N.E.K.O 标准验证器，因此没有可供 Market 校验的可信证据。请保留项目已有的自定义 jobs，并新增下方标准调用；如果某个 job 只是复制了标准验证器内部步骤，只替换那个 job。",
      diagnosticTone: "warning",
      actionSteps: [
        "在现有 verify.yml 中新增或替换 market_verify job；保留已有自定义 jobs",
        "push 新 commit，并等待 Verify N.E.K.O Plugin 运行完成",
        "回到原申请提交绑定新 commit 的 Revision，再重新读取验证状态",
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  workflow_evidence_missing: {
      reviewTitle: "标准验证没有生成 Market 证据",
      nextActorLabel: "下一步：作者重新接入并运行标准 Workflow",
      progressActorLabel: "需要你处理",
      guidance: "Actions 已结束，但运行产物中缺少 Market 所需的 evidence。请核对标准 market_verify job，同时保留项目已有的自定义 jobs，并为新 commit 重新运行。",
      diagnosticTone: "warning",
      actionSteps: [
        "在现有 verify.yml 中新增或核对 market_verify job；保留已有自定义 jobs",
        "push 新 commit，确认 Actions 中出现 Upload Market evidence 步骤",
        "回到原申请提交绑定新 commit 的 Revision，再重新读取验证状态",
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  workflow_evidence_invalid: {
      reviewTitle: "Market 验证证据无效",
      nextActorLabel: "下一步：作者用标准 Workflow 重新生成证据",
      progressActorLabel: "需要你处理",
      guidance: "Market 已找到 evidence，但文件格式或大小不符合可信证据契约。不要手工生成或修改 evidence，请让标准验证器重新生成。",
      diagnosticTone: "warning",
      actionSteps: [
        "用下方模板核对 market_verify job；不要删除其他自定义 jobs",
        "push 新 commit，让标准 Workflow 重新生成 evidence",
        "在原申请提交绑定新 commit 的 Revision，再重新读取验证状态",
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
  },
  workflow_evidence_mismatch: {
      reviewTitle: "验证证据不属于当前 commit",
      nextActorLabel: "下一步：作者为当前 commit 重新运行标准 Workflow",
      progressActorLabel: "需要你处理",
      guidance: "Actions evidence 与本申请锁定的 commit、运行编号或标准验证器版本不一致。请不要复用旧产物，提交新 commit 后重新验证。",
      diagnosticTone: "danger",
      actionSteps: [
        "确认本申请显示的 commit 是你准备审核的版本",
        "用标准 Workflow 为新 commit 生成新的 evidence",
        "回到本申请重新读取仓库并提交 Revision",
      ],
      showWorkflowTemplate: true,
      refreshRequiresRevision: true,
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
  review_persistence_failed: {
      reviewTitle: "Market 保存验证结果失败",
      nextActorLabel: "下一步：Market 管理员处理",
      progressActorLabel: "需要 Market 处理",
      guidance: "GitHub 验证已经返回，但 Market 未能保存可信结果。这是平台问题，你无需修改插件代码。",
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
  if (
    check.diagnostic_code === "workflow_not_run"
    && (check.execution_state === "queued" || check.execution_state === "running")
  ) {
    return {
      reviewTitle: "等待仓库验证状态",
      nextActorLabel: "下一步：等待 Market 完成状态读取",
      progressActorLabel: "系统处理中",
      guidance: "Market 正在等待当前 commit 的可选 Verify CI 结果；读取周期结束后如果仍无结果，将自动降级为人工审核。",
      diagnosticTone: "info",
    };
  }
  if (check.diagnostic_code && diagnosticGuidance[check.diagnostic_code]) {
    return diagnosticGuidance[check.diagnostic_code];
  }
  if (check.execution_state === "queued" || check.execution_state === "running") {
    const previousConclusion = verificationConclusionLabel(check.conclusion);
    if (previousConclusion) {
      return {
        reviewTitle: "正在重新读取 GitHub 验证状态",
        nextActorLabel: "下一步：等待 Market 读取结果",
        progressActorLabel: "系统处理中",
        guidance: `Market 正在重新读取当前 commit；上次结果会保留为${previousConclusion}，直到新的可信结果写入。`,
        diagnosticTone: "info",
      };
    }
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
    ? `正在等待可选 Verify CI，第 ${attemptCount}/${maxAttempts} 次读取；将在 ${retryTimeLabel(check.next_retry_at)} 再次读取，届时仍无结果会转人工审核。`
    : check.diagnostic_code === "workflow_not_run"
      && check.execution_state === "running"
      && attemptCount
      ? `正在进行第 ${attemptCount}/${maxAttempts} 次状态读取；读取窗口结束后仍无结果会转人工审核。`
      : null;
  const retrySummary = check.execution_state === "queued" && check.next_retry_at && attemptCount
    ? `平台将在 ${retryTimeLabel(check.next_retry_at)} 自动重试，已尝试 ${attemptCount}/${maxAttempts}；这属于平台运行问题，你无需修改代码。`
    : check.execution_state === "running" && attemptCount > 1
      ? `平台正在进行第 ${attemptCount}/${maxAttempts} 次自动重试，你暂时无需操作。`
      : null;
  const executionLabel = verificationDegraded
    ? "状态已读取"
    : previousConclusion && check.execution_state === "queued"
      ? "重新读取排队中"
      : previousConclusion && check.execution_state === "running"
        ? "重新读取中"
    : check.execution_state === "queued"
    ? "排队中"
    : check.execution_state === "running"
      ? "运行中"
      : "空闲";
  const conclusionLabel = verificationDegraded
    ? "未自动验证"
    : previousConclusion
      ? `上次${previousConclusion}`
      : currentConclusion ?? "尚无结论";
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
    ? `Market 正在重新读取当前 commit 的 GitHub Actions 验证状态；上次结果为${previousConclusion}。`
    : null;
  const diagnosticSummary = check.diagnostic_message
    ? workflowDiscoverySummary
      ? [check.diagnostic_message, workflowDiscoverySummary].join("；")
      : guidance.appendRetrySummary
      ? [check.diagnostic_message, retrySummary].filter(Boolean).join("；")
      : check.diagnostic_message
    : workflowDiscoverySummary ?? retrySummary;

  return {
    label: check.check_id === "plugin.verify" ? "GitHub Actions 验证" : "自动检查",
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
      ? "验证契约异常（不是代码扫描失败）"
      : `${check.finding_count} 项发现`,
    diagnosticTone: guidance.diagnosticTone,
    refreshLabel: check.conclusion == null ? "读取验证状态" : "重新读取验证状态",
    summary: diagnosticSummary ?? (isActive
      ? recheckSummary ?? "Market 正在读取当前 commit 的 GitHub Actions 验证状态，你暂时无需操作。"
      : check.conclusion === "failed"
        ? `发现 ${check.finding_count} 项问题，请查看下方明细并提交修复后的 commit。`
        : check.conclusion === "error" || check.conclusion === "stale"
          ? "Market 未能读取可信验证结论，请按责任提示处理，无需盲目修改代码。"
          : check.conclusion === "passed"
            ? "当前 commit 已通过 GitHub Actions 验证。"
            : check.conclusion === "waived"
              ? "该结果已由审核员记录理由后豁免，原检查结果仍保留。"
              : "尚未读取验证状态。标准 Verify CI 是可选增强；读取后若无结果，申请会降级为人工审核。"),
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
  intro: "准备一个可以公开访问的 GitHub 插件仓库。填写地址后，我们会自动读取仓库信息并检查是否符合投稿要求。",
  requirements: [
    "仓库名需要符合 n.e.k.o_plugin_<plugin_id>",
    "仓库根目录需要有 plugin.toml",
  ],
  localCheck: "建议提交前在 N.E.K.O 本体目录中运行 uv run neko-plugin check --release /path/to/plugin-repo。",
  afterSubmitIntro: "系统会先自动检查，再由审核员确认。你可以随时在“我的插件”中查看进度。",
  afterSubmit: [
    {
      title: "确认提交内容",
      description: "记录你这次提交的插件代码和展示信息",
    },
    {
      title: "自动检查插件",
      description: "检查插件结构、代码规范和打包配置",
    },
    {
      title: "审核员确认",
      description: "需要修改的内容会集中显示在“我的插件”中",
    },
    {
      title: "审核通过后发布",
      description: "按照页面提示创建正式版本并发布安装包",
    },
  ],
} as const;
