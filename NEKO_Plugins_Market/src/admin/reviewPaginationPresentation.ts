import { copy } from "../i18n/index.js";
type ReviewPaginationData = {
  page?: number;
  total_pages?: number;
  total?: number;
};

export function reviewPaginationPresentation(
  data: ReviewPaginationData | null | undefined,
  options: {
    fallbackPage: number;
    fallbackTotal: number;
    itemLabel: string;
    facetLabel?: string;
  },
) {
  const total = data?.total ?? options.fallbackTotal;
  const totalPages = Math.max(1, data?.total_pages ?? 1);
  const page = Math.min(Math.max(1, data?.page ?? options.fallbackPage), totalPages);
  const hasMultiplePages = totalPages > 1;
  const pagePrefix = total === 0 ? "" : copy("admin:auto.reviewPaginationPresentation.pageValueValue", { value1: page, value2: totalPages });
  const facetSuffix = hasMultiplePages && options.facetLabel
    ? ` · ${options.facetLabel}`
    : "";
  return {
    page,
    totalPages,
    total,
    hasMultiplePages,
    summary: copy("admin:auto.reviewPaginationPresentation.valueTotalValueValueValue", { value1: pagePrefix, value2: total, value3: options.itemLabel, value4: facetSuffix }),
  };
}
