import assert from "node:assert/strict";
import test from "node:test";

import { reviewJobAction } from "../src/admin/reviewJobPresentation.js";

type ReviewJob = Parameters<typeof reviewJobAction>[0][number];

function job(status: ReviewJob["status"], attemptCount = 1): ReviewJob {
  return {
    status,
    attempt_count: attemptCount
  };
}

test("automatic review action reflects the latest job lifecycle", () => {
  assert.deepEqual(reviewJobAction([]), {
    label: "运行自动审核",
    disabled: false,
    statusLabel: "尚未运行"
  });
  assert.equal(reviewJobAction([job("queued")]).disabled, true);
  assert.equal(reviewJobAction([job("running", 2)]).statusLabel, "正在执行 · 第 2 次尝试");
  assert.equal(reviewJobAction([job("completed")]).label, "重新运行自动审核");
  assert.equal(reviewJobAction([job("failed")]).disabled, false);
});
