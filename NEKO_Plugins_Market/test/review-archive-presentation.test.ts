import assert from "node:assert/strict";
import test from "node:test";

import { reviewTerminalPresentation } from "../src/admin/reviewArchivePresentation.js";

test("archive names who ended a canceled review", () => {
  assert.deepEqual(reviewTerminalPresentation("author_withdrawn", "canceled"), {
    label: "开发者撤回",
    description: "开发者主动结束了这次投稿",
    tone: "neutral",
  });
  assert.deepEqual(reviewTerminalPresentation("reviewer_closed", "canceled"), {
    label: "审核员关闭",
    description: "审核员未作通过或拒绝结论并关闭了投稿",
    tone: "warning",
  });
});

test("archive marks legacy canceled records as an unknown source", () => {
  assert.equal(reviewTerminalPresentation(null, "canceled").label, "关闭来源未知");
  assert.equal(reviewTerminalPresentation("approved", "approved").label, "已通过");
});
