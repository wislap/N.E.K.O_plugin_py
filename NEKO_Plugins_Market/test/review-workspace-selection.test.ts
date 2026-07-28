import assert from "node:assert/strict";
import test from "node:test";

import {
  activeReviewSubmissionId,
  linkedReviewSubmissionId,
} from "../src/admin/reviewWorkspaceSelection.js";

test("审核通知深链优先选中目标申请，即使它不在当前列表页", () => {
  const linked = linkedReviewSubmissionId("42");
  assert.equal(activeReviewSubmissionId(linked, [1, 2, 3]), 42);
});

test("无效深链回退到当前列表第一项", () => {
  assert.equal(linkedReviewSubmissionId("not-an-id"), null);
  assert.equal(activeReviewSubmissionId(null, [7, 8]), 7);
});
