export function linkedReviewSubmissionId(value: string | null) {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

/**
 * 中栏当前渲染哪一条投稿。
 *
 * 审核员的显式选择优先，且**不会**因为当前队列筛选把它排除而被丢弃（R7.2）：切个
 * 筛选不该让正在看的东西消失，被排除时左栏给提示条、中栏照旧渲染详情。只有没人选
 * 过时才回落到列表第一条；两者都没有才是「未选择」，此时中栏才显示空态（R7.6）。
 */
export function activeReviewSubmissionId(
  selectedId: number | null,
  listedIds: readonly number[],
) {
  return selectedId ?? listedIds[0] ?? null;
}
