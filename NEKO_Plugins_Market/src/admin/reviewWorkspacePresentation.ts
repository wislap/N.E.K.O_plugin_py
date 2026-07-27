import type {
  ReviewCheckConclusion,
  ReviewCheckExecutionState,
} from "./reviewCheckState.js";
import type { SubmissionReviewProgress } from "../lib/review-progress.js";

type MatrixCheckSummary = {
  execution_state: ReviewCheckExecutionState;
  conclusion: ReviewCheckConclusion | null;
  finding_count: number;
};

export type ReviewProgressPresentation = {
  title: string;
  description: string;
  nextActorLabel: string;
  tone: "neutral" | "info" | "warning" | "danger" | "success";
  actionLabel: "运行系统检查" | "重新运行系统检查" | null;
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

function presentProgress(progress: SubmissionReviewProgress): ReviewProgressPresentation {
  const finding = findingLabel(progress.automated_check?.finding_count ?? 0);
  if (progress.phase === "checking") {
    return {
      title: progress.title,
      description: progress.description,
      nextActorLabel: "下一步：等待系统检查",
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "author_action") {
    return {
      title: progress.title,
      description: progress.description,
      nextActorLabel: "下一步：等待作者修复 · 可接手查看",
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (progress.phase === "system_attention") {
    return {
      title: progress.title,
      description: progress.description,
      nextActorLabel: "下一步：管理员处理",
      tone: "danger",
      actionLabel: progress.automated_check?.conclusion == null
        ? "运行系统检查"
        : "重新运行系统检查",
      findingLabel: finding,
    };
  }
  if (progress.phase === "awaiting_human") {
    return {
      title: progress.title,
      description: progress.description,
      nextActorLabel: "下一步：可接手人工审核",
      tone: "success",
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
      title: "自动检查进行中",
      description: "系统正在检查当前快照，完成后会自动更新结果。",
      nextActorLabel: "下一步：等待系统检查",
      tone: "info",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (checks.some((check) => check.conclusion === "error" || check.conclusion === "stale")) {
    return {
      title: "自动检查执行异常",
      description: "平台检查未完成，投稿者无需修改代码。请重新运行系统检查。",
      nextActorLabel: "下一步：管理员处理",
      tone: "danger",
      actionLabel: "重新运行系统检查",
      findingLabel: finding,
    };
  }
  if (checks.some((check) => check.conclusion === "failed")) {
    return {
      title: "自动检查未通过",
      description: `发现 ${findingCount} 项问题。等待作者修复后提交新版本，也可以先接手查看详情。`,
      nextActorLabel: "下一步：等待作者修复 · 可接手查看",
      tone: "warning",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  if (checks.length > 0 && checks.every((check) => check.conclusion === "passed" || check.conclusion === "waived")) {
    return {
      title: "自动检查已完成",
      description: "当前快照可以进入人工审核。",
      nextActorLabel: "下一步：可接手人工审核",
      tone: "success",
      actionLabel: null,
      findingLabel: finding,
    };
  }
  return {
    title: "等待自动检查",
    description: "当前快照尚无检查结论。",
    nextActorLabel: "下一步：等待系统检查",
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
  return progress ? presentProgress(progress) : fallbackProgress(matrixChecks);
}
