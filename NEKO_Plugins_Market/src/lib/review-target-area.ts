import { copy } from "../i18n/index.js";
import type { ReviewComment } from "../services/admin/types.js";

/**
 * 审核意见目标区域（`target_area`）的两侧单一来源（R3.6）。
 *
 * 与 `review-severity.ts` 分开成两个模块：severity 是 4 项的封闭枚举，
 * target_area 有 9 项且更可能随后端演进增减，两者的变更节奏不同。
 *
 * 标签**直接复用作者侧 `SubmissionDetailWorkspace.tsx` 的 `targetAreaLabels()`
 * 已在用的 `submission:auto.submissionDetailWorkspace.*` key**，零新增 key：
 * 审核员侧原先走 `admin:auto.reviewWorkspace.*` 的另一份平行译文，同一个区域两
 * 侧可能写成两个词（en-US 的 `protocol` 与术语表登记的 `license` 就已经分叉）。
 * 改为共用一批 key 后，两侧逐字一致。
 *
 * 与 `review-severity.ts` 同理，标签在**调用时**求值：`copy()` 依赖运行时
 * locale，模块作用域调用会把首次加载的语言固化下来。因此导出全是函数。
 */

/**
 * 目标区域取值。从 `ReviewComment["target_area"]` 派生而不另立字面量联合：
 * 后端枚举增减时 `Record` 的完备性检查会一起编译失败。作者侧
 * `SubmissionWorkspaceFeedbackItem["target_area"]` 与之逐字相同，可直接互用。
 */
export type ReviewTargetArea = ReviewComment["target_area"];

/** 与作者侧 `targetAreaLabels()` 逐字一致的标签。 */
function targetAreaLabels(): Record<ReviewTargetArea, string> {
  return {
    ownership: copy("submission:auto.submissionDetailWorkspace.ownership"),
    metadata: copy("submission:auto.submissionDetailWorkspace.metadata"),
    code: copy("submission:auto.submissionDetailWorkspace.code"),
    security: copy("submission:auto.submissionDetailWorkspace.safety"),
    packaging: copy("submission:auto.submissionDetailWorkspace.pack"),
    license: copy("submission:auto.submissionDetailWorkspace.protocol"),
    docs: copy("submission:auto.submissionDetailWorkspace.document"),
    release: copy("submission:auto.submissionDetailWorkspace.release"),
    other: copy("submission:auto.submissionDetailWorkspace.other"),
  };
}

/**
 * 目标区域的本地化标签。取值落在枚举外时回落成取值原文，卡片其余内容不受影响
 * （R3.8）——这种数据只会来自后端新增枚举而前端类型尚未跟上。
 */
export function reviewTargetAreaLabel(targetArea: ReviewTargetArea): string {
  return targetAreaLabels()[targetArea] ?? targetArea;
}

/**
 * 目标区域下拉框的全部可选项：9 项，顺序与作者侧 `targetAreaLabels()` 的声明
 * 顺序一致（也是审核员侧改造前 `areaOptions()` 的顺序），不按字母序。
 */
export function reviewTargetAreaOptions(): Array<{ value: ReviewTargetArea; label: string }> {
  const labels = targetAreaLabels();
  const order: ReviewTargetArea[] = [
    "ownership",
    "metadata",
    "code",
    "security",
    "packaging",
    "license",
    "docs",
    "release",
    "other",
  ];
  return order.map((value) => ({ value, label: labels[value] }));
}
