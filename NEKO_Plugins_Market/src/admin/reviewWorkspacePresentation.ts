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
      label: "等待作者",
      description: "等待作者修复或补充信息",
      tone: "neutral" as const,
    };
  }
  if (bucket === "system") {
    return {
      label: "系统处理中",
      description: "自动验证正在读取或执行",
      tone: "info" as const,
    };
  }
  return {
    label: "需要审核",
    description: "需要审核员判断或操作",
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
  actionLabel: "读取验证状态" | "重新读取验证状态" | null;
  findingLabel: string | null;
};

export function reviewSubmissionStatusLabel(status: "draft" | "submitted" | "in_review" | "closed") {
  if (status === "submitted") return "已提交";
  if (status === "in_review") return "人工审核中";
  if (status === "closed") return "已关闭";
  return "草稿";
}

export function reviewSubmissionWaitLabel(value: string | null | undefined, now = new Date()) {
  if (!value) return "尚未提交";
  const submittedAt = new Date(value);
  if (Number.isNaN(submittedAt.getTime())) return "提交时间未知";
  const elapsedHours = Math.max(0, Math.floor((now.getTime() - submittedAt.getTime()) / 3_600_000));
  if (elapsedHours < 1) return "刚刚提交";
  const days = Math.floor(elapsedHours / 24);
  const hours = elapsedHours % 24;
  if (days === 0) return `已等待 ${hours} 小时`;
  return hours === 0 ? `已等待 ${days} 天` : `已等待 ${days} 天 ${hours} 小时`;
}

function findingLabel(count: number) {
  return count > 0 ? `${count} 项发现` : null;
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
      title: "正在读取 GitHub 验证状态",
      description: "Market 正在读取当前 commit 的 GitHub Actions 验证证据，你暂时无需操作。",
      nextActorLabel: "下一步：等待 GitHub 验证状态",
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "author_action") {
    return {
      title: "GitHub Actions 验证未通过",
      description: "插件仓库的 GitHub Actions 验证未通过；等待作者修复并提交新 commit 后更新申请快照。",
      nextActorLabel: "下一步：等待作者修复 · 可接手查看",
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "system_attention") {
    if (progress.automated_check?.conclusion == null) {
      return {
        title: "等待读取仓库验证状态",
        description: "标准 Verify CI 是可选增强；请读取当前 commit 的验证状态，无运行结果时将降级为人工审核。",
        nextActorLabel: "下一步：读取当前 commit 验证状态",
        tone: "neutral",
        actionLabel: "读取验证状态",
        findingLabel: finding,
      };
    }
    return {
      title: "GitHub 验证状态异常",
      description: "Market 未能读取当前 commit 的可信 GitHub Actions 验证结论；请查看检查矩阵诊断后重新读取状态。",
      nextActorLabel: "下一步：管理员处理",
      tone: "danger",
      actionLabel: "重新读取验证状态",
      findingLabel: finding,
    };
  }
  if (progress.phase === "awaiting_human") {
    return {
      title: "GitHub Actions 验证已通过",
      description: "当前 commit 的 GitHub Actions 验证已通过，可以进入人工审核。",
      nextActorLabel: "下一步：可接手人工审核",
      tone: "success",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "degraded_review") {
    return {
      title: "未自动验证 · 人工审核",
      description: progress.description,
      nextActorLabel: "下一步：审核员人工核对",
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "human_review") {
    return {
      title: progress.title,
      description: progress.description,
      nextActorLabel: "下一步：继续人工审核",
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  return {
    title: progress.title,
    description: progress.description,
    nextActorLabel: "流程已结束",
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
      title: "正在读取 GitHub 验证状态",
      description: "Market 正在读取插件仓库为当前 commit 生成的 GitHub Actions 证据。",
      nextActorLabel: "下一步：等待验证状态更新",
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (checks.some((check) => check.conclusion === "error" || check.conclusion === "stale")) {
    return {
      title: "GitHub 验证状态读取异常",
      description: "Market 未能读取可信验证结论；请查看检查矩阵中的诊断和责任归属。",
      nextActorLabel: "下一步：管理员处理",
      tone: "danger",
      actionLabel: "重新读取验证状态",
      findingLabel: finding,
    };
  }
  if (checks.some((check) => check.conclusion === "failed")) {
    return {
      title: "GitHub Actions 验证未通过",
      description: `发现 ${findingCount} 项问题。等待作者修复后提交新版本，也可以先接手查看详情。`,
      nextActorLabel: "下一步：等待作者修复 · 可接手查看",
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (checks.length > 0 && checks.every((check) => check.conclusion === "passed" || check.conclusion === "waived")) {
    return {
      title: "GitHub Actions 验证已完成",
      description: "当前快照可以进入人工审核。",
      nextActorLabel: "下一步：可接手人工审核",
      tone: "success",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  return {
    title: "等待读取仓库验证状态",
    description: "标准 Verify CI 是可选增强；读取后无运行结果时将降级为人工审核。",
    nextActorLabel: "下一步：读取当前 commit 验证状态",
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
