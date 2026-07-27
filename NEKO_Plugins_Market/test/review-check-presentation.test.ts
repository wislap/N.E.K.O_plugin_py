import assert from "node:assert/strict";
import test from "node:test";
import {
  reviewCheckAction,
  reviewCheckConclusionPresentation,
  reviewCheckExecutionPresentation,
  reviewCheckRetryPresentation
} from "../src/admin/reviewCheckPresentation.js";

test("check matrix distinguishes execution state from check conclusion", () => {
  assert.equal(reviewCheckExecutionPresentation("queued").label, "排队中");
  assert.equal(reviewCheckConclusionPresentation("failed").label, "未通过");
  assert.equal(reviewCheckConclusionPresentation("error").label, "运行异常");
  assert.equal(reviewCheckConclusionPresentation("waived").label, "已豁免");
  assert.equal(reviewCheckConclusionPresentation("stale").label, "结果已过期");
  assert.equal(reviewCheckConclusionPresentation(null).label, "尚无结论");
});

test("only active checks disable their per-row run action", () => {
  assert.deepEqual(reviewCheckAction("idle", null), {
    label: "运行检查",
    disabled: false
  });
  assert.deepEqual(reviewCheckAction("running", "failed"), {
    label: "检查运行中",
    disabled: true
  });
  assert.deepEqual(reviewCheckAction("idle", "failed"), {
    label: "重新运行",
    disabled: false
  });
});

test("scheduled and running retries show finite attempt progress", () => {
  const scheduled = reviewCheckRetryPresentation({
    execution_state: "queued",
    conclusion: null,
    attempt_count: 1,
    max_attempts: 3,
    next_retry_at: "2026-07-28T02:32:00Z"
  });
  assert.match(scheduled ?? "", /^自动重试等待中 · 已尝试 1\/3 · .+ 重试$/);

  assert.equal(reviewCheckRetryPresentation({
    execution_state: "running",
    conclusion: null,
    attempt_count: 2,
    max_attempts: 3,
    next_retry_at: null
  }), "自动重试中 · 第 2/3 次");
});

test("terminal retry failure returns to an explicit manual rerun state", () => {
  assert.equal(reviewCheckRetryPresentation({
    execution_state: "idle",
    conclusion: "error",
    attempt_count: 3,
    max_attempts: 3,
    next_retry_at: null
  }), "自动重试已结束 · 共尝试 3 次 · 可手动重新运行");
  assert.deepEqual(reviewCheckAction("idle", "error"), {
    label: "重新运行",
    disabled: false
  });
});

test("retry presentation stays absent for legacy check rows without retry metadata", () => {
  assert.equal(reviewCheckRetryPresentation({
    execution_state: "queued",
    conclusion: null
  }), null);
});
