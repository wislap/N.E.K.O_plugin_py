import { copy } from "../i18n/index.js";
import type { ReviewComment } from "../services/admin/types.js";

/**
 * 审核意见严重程度的两侧单一来源（R3.1 / R3.2 / R3.3）。
 *
 * 审核员侧原先在 `ReviewWorkspace.tsx` 里硬编码英文 `Critical / Major / Minor /
 * Nitpick`，作者侧在 `SubmissionDetailWorkspace.tsx` 的 `severityMeta()` 里用
 * 「必须修复 / 重要问题 / 一般建议 / 细节建议」。同一条意见两个人看到两套词，
 * 共用一条线程后无法指称同一件事。这里把作者侧那套（措辞与样式类）抬成共享
 * 模块，审核员侧照抄，**不新增任何 i18n key**：标签仍取自
 * `submission:auto.submissionDetailWorkspace.{mustBeRepaired,importantQuestions,
 * generalAdvice,detailedSuggestions}`。
 *
 * 标签在**调用时**求值而非模块加载时：`copy()` 依赖运行时 locale，模块作用域
 * 调用会被 `tools/verify-no-hardcoded-copy.mjs` 拦下，也会把首次加载的语言固化。
 * 因此三个导出全是函数。
 */

/**
 * 严重程度取值。刻意从 `ReviewComment["severity"]` 派生而不另立字面量联合：
 * 后端枚举一旦增减，这里跟着 `Record` 的完备性检查一起编译失败，而不是静悄悄
 * 少一项。作者侧 `SubmissionWorkspaceFeedbackItem["severity"]`（即
 * `SubmissionReviewComment["severity"]`）与之逐字相同，可直接互用。
 */
export type ReviewSeverity = ReviewComment["severity"];

/** 与作者侧 `severityMeta()` 改造前逐字一致的标签与样式类。 */
function severityMeta(): Record<ReviewSeverity, { label: string; className: string }> {
  return {
    critical: {
      label: copy("submission:auto.submissionDetailWorkspace.mustBeRepaired"),
      className: "border-rose-500/30 bg-rose-500/10 text-rose-300",
    },
    major: {
      label: copy("submission:auto.submissionDetailWorkspace.importantQuestions"),
      className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
    },
    minor: {
      label: copy("submission:auto.submissionDetailWorkspace.generalAdvice"),
      className: "border-blue-500/30 bg-blue-500/10 text-blue-300",
    },
    nitpick: {
      label: copy("submission:auto.submissionDetailWorkspace.detailedSuggestions"),
      className: "border-slate-500/30 bg-slate-500/10 text-slate-300",
    },
  };
}

/**
 * 严重程度的本地化标签。取值落在枚举外时回落成取值原文，卡片其余内容不受影响
 * （R3.8）——这种数据只会来自后端新增枚举而前端尚未跟上。
 */
export function reviewSeverityLabel(severity: ReviewSeverity): string {
  return severityMeta()[severity]?.label ?? severity;
}

/** 严重程度的样式类。枚举外取值回落成中性灰，与 `nitpick` 同款。 */
export function reviewSeverityClass(severity: ReviewSeverity): string {
  return severityMeta()[severity]?.className
    ?? "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

/**
 * 严重程度下拉框的全部可选项：恰好 4 项，按严重程度递减排列
 * （`critical` / `major` / `minor` / `nitpick`），不按字母序（R3.3）。
 */
export function reviewSeverityOptions(): Array<{ value: ReviewSeverity; label: string }> {
  const meta = severityMeta();
  const order: ReviewSeverity[] = ["critical", "major", "minor", "nitpick"];
  return order.map((value) => ({ value, label: meta[value].label }));
}
