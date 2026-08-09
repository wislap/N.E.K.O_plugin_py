import assert from "node:assert/strict";
import test from "node:test";

import {
  activeReviewSubmissionId,
  linkedReviewSubmissionId,
} from "../src/admin/reviewWorkspaceSelection.js";

test("审核通知深链可以解析列表外的目标，供工作区首次定位", () => {
  assert.equal(linkedReviewSubmissionId("42"), 42);
});

test("常规选中项必须属于当前责任队列", () => {
  assert.equal(activeReviewSubmissionId(2, [1, 2, 3]), 2);
  assert.equal(activeReviewSubmissionId(42, [1, 2, 3]), 1);
  assert.equal(activeReviewSubmissionId(42, []), null);
});

test("无效深链回退到当前列表第一项", () => {
  assert.equal(linkedReviewSubmissionId("not-an-id"), null);
  assert.equal(activeReviewSubmissionId(null, [7, 8]), 7);
});
