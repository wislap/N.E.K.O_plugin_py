import assert from "node:assert/strict";
import test from "node:test";
import {
  reviewCheckAction,
  reviewCheckBadgePresentation,
  reviewCheckConclusionPresentation,
  reviewCheckExecutionPresentation,
  reviewCheckRetryPresentation
} from "../src/admin/reviewCheckPresentation.js";
import { presentVerificationCheck } from "../src/lib/submission-review-presentation.js";

test("check matrix distinguishes execution state from check conclusion", () => {
  assert.equal(reviewCheckExecutionPresentation("queued").label, "排队中");
  assert.equal(reviewCheckConclusionPresentation("failed").label, "未通过");
  assert.equal(reviewCheckConclusionPresentation("error").label, "运行异常");
  assert.equal(reviewCheckConclusionPresentation("waived").label, "已豁免");
  assert.equal(reviewCheckConclusionPresentation("stale").label, "结果已过期");
  assert.equal(reviewCheckConclusionPresentation(null).label, "尚无结论");
});

test("check matrix badges identify a retained conclusion during reread", () => {
  const presentation = reviewCheckBadgePresentation({
    check_id: "plugin.verify",
    execution_state: "running",
    conclusion: "passed",
    finding_count: 0,
  });

  assert.equal(presentation.execution.label, "重新读取中");
  assert.equal(presentation.conclusion.label, "上次通过");
});

test("check actions appear only when the current state has a useful reviewer operation", () => {
  assert.deepEqual(reviewCheckAction("idle", null), {
    label: "读取验证状态",
    disabled: false
  });
  assert.equal(reviewCheckAction("running", "failed"), null);
  assert.equal(reviewCheckAction("idle", "failed", "none"), null);
  assert.deepEqual(reviewCheckAction("idle", "error", "reviewer"), {
    label: "重新处理",
    disabled: false,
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
  }), "自动重试已结束 · 共尝试 3 次 · 可手动重新读取");
  assert.deepEqual(reviewCheckAction("idle", "error", "reviewer"), {
    label: "重新处理",
    disabled: false
  });
});

test("optional workflow discovery is not duplicated by the secondary retry label", () => {
  const waiting = reviewCheckRetryPresentation({
    execution_state: "queued",
    conclusion: "error",
    attempt_count: 2,
    max_attempts: 3,
    next_retry_at: "2026-08-03T02:00:20Z",
    diagnostic_code: "workflow_not_run",
  });
  assert.equal(waiting, null);

  const degraded = reviewCheckRetryPresentation({
    execution_state: "idle",
    conclusion: "error",
    attempt_count: 3,
    max_attempts: 3,
    diagnostic_code: "workflow_not_run",
  });
  assert.equal(degraded, null);
});

test("reviewer check matrix explains GitHub diagnostics without runner internals", () => {
  const presentation = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
    diagnostic_code: "workflow_disabled",
    diagnostic_message: "标准验证 workflow 已被禁用",
  });

  assert.equal(presentation.label, "GitHub Actions 验证");
  assert.equal(presentation.reviewTitle, "需要配置自动检查");
  assert.match(presentation.summary, /管理员会协助配置/);
  assert.equal(presentation.technicalMessage, "标准验证 workflow 已被禁用");
  assert.equal(presentation.nextActorLabel, "由管理员协助，或由审核员继续人工审核");
  assert.doesNotMatch(presentation.guidance, /runner|docker|workspace/i);
});

test("retry presentation stays absent for legacy check rows without retry metadata", () => {
  assert.equal(reviewCheckRetryPresentation({
    execution_state: "queued",
    conclusion: null
  }), null);
});
