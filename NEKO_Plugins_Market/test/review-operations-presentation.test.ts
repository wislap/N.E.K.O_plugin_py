import assert from "node:assert/strict";
import test from "node:test";
import {
  effectiveReviewWorkerHealth,
  reviewFailureRateLabel,
  reviewInfrastructureFailureSummary,
  reviewOperationsDataIsStale,
  reviewQueueActivityLabel,
  reviewWorkerHealthLabel
} from "../src/admin/reviewOperationsPresentation.js";

test("worker operations uses explicit health language", () => {
  assert.equal(reviewWorkerHealthLabel("healthy"), "健康");
  assert.equal(reviewWorkerHealthLabel("stale"), "心跳超时");
  assert.equal(reviewWorkerHealthLabel("offline"), "已离线");
});

test("cached operations data ages into a visible stale state", () => {
  const now = Date.parse("2026-07-19T12:01:00Z");
  assert.equal(
    reviewOperationsDataIsStale("2026-07-19T12:00:00Z", now),
    true
  );
  assert.equal(
    effectiveReviewWorkerHealth("healthy", "2026-07-19T12:00:00Z", now),
    "stale"
  );
  assert.equal(
    effectiveReviewWorkerHealth("offline", "2026-07-19T11:00:00Z", now),
    "offline"
  );
});

test("worker failure rate is shown as an operator-friendly percentage", () => {
  assert.equal(reviewFailureRateLabel(0), "0%");
  assert.equal(reviewFailureRateLabel(0.125), "13%");
  assert.equal(reviewFailureRateLabel(1), "100%");
});

test("worker operations shows the infrastructure failure numerator and real denominator", () => {
  assert.equal(reviewInfrastructureFailureSummary(2, 5, 0.4), "2 / 5 · 40%");
  assert.equal(reviewInfrastructureFailureSummary(0, 0, 0), "0 / 0 · 0%");
  assert.equal(reviewInfrastructureFailureSummary(2, 5, 0.25), "2 / 5 · 25%");
});

test("worker operations identifies scheduled retries and their next time", () => {
  assert.match(reviewQueueActivityLabel({
    queued: 3,
    running: 1,
    retry_scheduled: 1,
    next_retry_at: "2026-07-28T02:32:00Z"
  }), /^3（自动重试 1） \/ 1 · 下次 .+$/);
});

test("worker operations remains compatible before retry metadata exists", () => {
  assert.equal(reviewQueueActivityLabel({
    queued: 2,
    running: 0
  }), "2 / 0");
});
