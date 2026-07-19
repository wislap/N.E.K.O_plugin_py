import assert from "node:assert/strict";
import test from "node:test";

import {
  reviewApprovalStatusClass,
  reviewApprovalStatusLabel
} from "../src/admin/reviewApprovalPresentation.js";

test("approval readiness uses distinct language for waiting, blocked, and infrastructure attention", () => {
  assert.equal(reviewApprovalStatusLabel("ready"), "可以通过");
  assert.equal(reviewApprovalStatusLabel("waiting"), "等待自动检查");
  assert.equal(reviewApprovalStatusLabel("blocked"), "暂不可通过");
  assert.equal(reviewApprovalStatusLabel("attention"), "检查异常，需处理");
  assert.match(reviewApprovalStatusClass("blocked"), /red/);
  assert.match(reviewApprovalStatusClass("attention"), /orange/);
});
