import assert from "node:assert/strict";
import test from "node:test";

import { reviewPaginationPresentation } from "../src/admin/reviewPaginationPresentation.js";

test("empty review collections do not claim page one of zero", () => {
  assert.deepEqual(reviewPaginationPresentation(
    { page: 1, total_pages: 0, total: 0 },
    { fallbackPage: 1, fallbackTotal: 0, itemLabel: "个开放投稿" },
  ), {
    page: 1,
    totalPages: 1,
    total: 0,
    hasMultiplePages: false,
    summary: "共 0 个开放投稿",
  });
});

test("multi-page review collections explain that facets are global", () => {
  assert.equal(reviewPaginationPresentation(
    { page: 2, total_pages: 3, total: 250 },
    {
      fallbackPage: 2,
      fallbackTotal: 100,
      itemLabel: "条归档",
      facetLabel: "分类数量为全部归档统计",
    },
  ).summary, "第 2 / 3 页 · 共 250 条归档 · 分类数量为全部归档统计");
});
