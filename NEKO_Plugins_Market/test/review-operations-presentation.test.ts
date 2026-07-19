import assert from "node:assert/strict";
import test from "node:test";
import {
  effectiveReviewWorkerHealth,
  reviewFailureRateLabel,
  reviewOperationsDataIsStale,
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
