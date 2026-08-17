import assert from "node:assert/strict";
import test from "node:test";

import {
  activeReviewSubmissionId,
  linkedReviewSubmissionId,
} from "../src/admin/reviewWorkspaceSelection.js";

test("审核通知深链可以解析列表外的目标，供工作区首次定位", () => {
  assert.equal(linkedReviewSubmissionId("42"), 42);
});

test("显式选中项不因当前责任队列筛选而被丢弃", () => {
  assert.equal(activeReviewSubmissionId(2, [1, 2, 3]), 2);
  assert.equal(activeReviewSubmissionId(42, [1, 2, 3]), 42);
  assert.equal(activeReviewSubmissionId(42, []), 42);
});

test("无效深链回退到当前列表第一项", () => {
  assert.equal(linkedReviewSubmissionId("not-an-id"), null);
  assert.equal(activeReviewSubmissionId(null, [7, 8]), 7);
});

test("没有选中项且列表为空时才是未选择", () => {
  assert.equal(activeReviewSubmissionId(null, []), null);
});
