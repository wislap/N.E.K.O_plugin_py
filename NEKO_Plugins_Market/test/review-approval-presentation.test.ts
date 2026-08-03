import assert from "node:assert/strict";
import test from "node:test";

import {
  canWaiveAutomatedCheckResult,
  reviewApprovalStatusClass,
  reviewApprovalStatusLabel
} from "../src/admin/reviewApprovalPresentation.js";

test("approval readiness uses distinct language for waiting, blocked, and infrastructure attention", () => {
  assert.equal(reviewApprovalStatusLabel("ready"), "可以通过");
  assert.equal(
    reviewApprovalStatusLabel("ready", true),
    "可人工审核（未自动验证）",
  );
  assert.equal(reviewApprovalStatusLabel("waiting"), "等待读取仓库验证状态");
  assert.equal(reviewApprovalStatusLabel("blocked"), "暂不可通过");
  assert.equal(reviewApprovalStatusLabel("attention"), "检查异常，需处理");
  assert.match(reviewApprovalStatusClass("blocked"), /red/);
  assert.match(reviewApprovalStatusClass("attention"), /orange/);
});

test("legacy waiver action stays generic and requires explicit eligibility", () => {
  assert.equal(canWaiveAutomatedCheckResult({ state: "failed", evidence_run_id: 42, waiver: null, waiver_eligible: true }), true);
  assert.equal(canWaiveAutomatedCheckResult({ state: "failed", evidence_run_id: 42, waiver: null, waiver_eligible: false }), false);
  assert.equal(canWaiveAutomatedCheckResult({ state: "failed", evidence_run_id: 42, waiver: { id: 1 }, waiver_eligible: false }), false);
  assert.equal(canWaiveAutomatedCheckResult({ state: "error", evidence_run_id: 42, waiver: null, waiver_eligible: false }), false);
  assert.equal(canWaiveAutomatedCheckResult({ state: "failed", evidence_run_id: null, waiver: null, waiver_eligible: true }), false);
});
