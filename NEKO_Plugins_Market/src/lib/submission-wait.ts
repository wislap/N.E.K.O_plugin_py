import { copy } from "../i18n/index.js";

/**
 * 计算投稿等待时长文案。审核员侧与作者侧共用同一实现，保证同一投稿在同一时刻
 * 两侧看到相同的分档结果。
 *
 * `value` 由调用方传入 `submitted_at`，缺失时回退 `created_at`；
 * `now` 默认取渲染时刻。
 */
export function submissionWaitLabel(value: string | null | undefined, now = new Date()) {
  if (!value) return copy("admin:auto.reviewWorkspacePresentation.notSubmittedYet");
  const submittedAt = new Date(value);
  if (Number.isNaN(submittedAt.getTime())) return copy("admin:auto.reviewWorkspacePresentation.submissionTimeUnknown");
  const elapsedHours = Math.max(0, Math.floor((now.getTime() - submittedAt.getTime()) / 3_600_000));
  if (elapsedHours < 1) return copy("admin:auto.reviewWorkspacePresentation.justSubmitted");
  const days = Math.floor(elapsedHours / 24);
  const hours = elapsedHours % 24;
  if (days === 0) return copy("admin:auto.reviewWorkspacePresentation.waitedValueHours", { value1: hours });
  return hours === 0 ? copy("admin:auto.reviewWorkspacePresentation.waitedValueDays", { value1: days }) : copy("admin:auto.reviewWorkspacePresentation.waitedValueDaysValueHours", { value1: days, value2: hours });
}
