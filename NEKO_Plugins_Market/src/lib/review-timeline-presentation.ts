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

const actorLabels: Record<ReviewTimelineActorRole, string> = {
  author: "投稿者",
  reviewer: "审核员",
  system: "系统",
};

const nextActorLabels: Record<ReviewTimelineNextActor, string> = {
  author: "下一步由投稿者处理",
  reviewer: "下一步由审核员处理",
  system: "下一步由系统处理",
  none: "流程已结束",
};

function checkCompletedPresentation(item: ReviewTimelineItem): ReviewTimelinePresentation {
  const checkLabel = reviewTimelineCheckLabel(item);
  const findingDescription = typeof item.finding_count === "number"
    ? `发现 ${item.finding_count} 项检查问题`
    : null;
  if (item.outcome === "passed") {
    return basePresentation(item, `${checkLabel}通过`, findingDescription, "success");
  }
  if (item.outcome === "failed") {
    return basePresentation(item, `${checkLabel}未通过`, findingDescription, "danger");
  }
  if (item.outcome === "error") {
    return basePresentation(item, `${checkLabel}异常`, item.detail ?? "检查没有产生可信结论", "warning");
  }
  return basePresentation(item, `${checkLabel}完成`, findingDescription, "info");
}

function reviewTimelineCheckLabel(item: ReviewTimelineItem) {
  if (item.check_id === "plugin.verify") return "GitHub Actions 验证";
  if (item.check_id === "python.ruff") return "历史 Ruff 检查";
  return "自动验证";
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
    actorLabel: actorLabels[item.actor_role],
    nextActorLabel: item.next_actor ? nextActorLabels[item.next_actor] : null,
    tone,
  };
}

export function presentReviewTimelineItem(item: ReviewTimelineItem): ReviewTimelinePresentation {
  switch (item.kind) {
    case "draft_created":
      return basePresentation(item, "创建申请草稿", null, "neutral");
    case "revision_created": {
      const revision = item.metadata.revision_number;
      return basePresentation(
        item,
        "提交新的 Revision",
        typeof revision === "number" ? `Revision ${revision}` : null,
        "info"
      );
    }
    case "submitted":
      return basePresentation(item, "提交插件申请", "申请已进入审核队列", "info");
    case "check_queued":
      return basePresentation(item, `${reviewTimelineCheckLabel(item)}已排队`, null, "info");
    case "check_started":
      return basePresentation(item, `${reviewTimelineCheckLabel(item)}开始读取`, null, "info");
    case "check_completed":
      return checkCompletedPresentation(item);
    case "check_failed":
      return basePresentation(item, `${reviewTimelineCheckLabel(item)}读取失败`, item.detail ?? "Market 未能读取验证状态", "warning");
    case "review_started":
      return basePresentation(item, "审核员接手人工审核", null, "info");
    case "commented":
      return basePresentation(item, "新增人工审核意见", null, "warning");
    case "comment_updated":
      return basePresentation(item, "更新人工审核意见", null, "neutral");
    case "comment_resolved":
      return basePresentation(item, "审核意见已解决", null, "success");
    case "comment_reopened":
      return basePresentation(item, "重新打开审核意见", null, "warning");
    case "waiver_created":
      return basePresentation(item, `${reviewTimelineCheckLabel(item)}结果已豁免`, item.detail ?? null, "warning");
    case "waiver_revoked":
      return basePresentation(item, `${reviewTimelineCheckLabel(item)}结果豁免已撤销`, null, "warning");
    case "approved":
      return basePresentation(item, "插件申请已通过", item.detail ?? null, "success");
    case "rejected":
      return basePresentation(item, "插件申请未通过", item.detail ?? null, "danger");
    case "closed":
      return basePresentation(item, "审核已关闭", item.detail ?? null, "neutral");
    case "reopened":
      return basePresentation(item, "审核已重新打开", null, "info");
    case "withdrawn":
      return basePresentation(item, "投稿者撤回申请", item.detail ?? null, "neutral");
  }
}

export function formatReviewTimelineOccurredAt(
  value: string,
  options: { locale?: string; timeZone?: string } = {}
) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const parts = new Intl.DateTimeFormat(options.locale ?? "zh-CN", {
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
