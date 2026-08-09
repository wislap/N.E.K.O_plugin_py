import assert from "node:assert/strict";
import test from "node:test";
import {
  effectiveReviewWorkerHealth,
  reviewFailureRateLabel,
  reviewInfrastructureFailureSummary,
  reviewInfrastructureAlert,
  reviewOperationsDataIsStale,
  reviewQueueActivityLabel,
  reviewWorkerHealthLabel
} from "../src/admin/reviewOperationsPresentation.js";

const healthyOperations = {
  generated_at: "2026-07-19T12:00:00Z",
  queue: {
    queued: 0,
    running: 0,
    completed_last_24h: 10,
    failed_last_24h: 0,
    terminal_last_24h: 10,
    failure_rate_last_24h: 0,
  },
  active_jobs: [],
  workers: [{
    worker_id: "review-worker-1",
    health: "healthy" as const,
    activity: "idle" as const,
    started_at: "2026-07-19T11:00:00Z",
    last_seen_at: "2026-07-19T12:00:00Z",
  }],
  maintenance: {
    job_count: 0,
    evidence_run_count: 0,
    finding_count: 0,
    waiver_count: 0,
    cleanup_eligible_job_count: 0,
    cleanup_eligible_evidence_run_count: 0,
    keep_runs_per_snapshot: 5,
    job_retention_days: 30,
    evidence_retention_days: 30,
  },
};

test("workspace stays quiet while review infrastructure is healthy", () => {
  assert.equal(
    reviewInfrastructureAlert(healthyOperations, Date.parse("2026-07-19T12:00:20Z")),
    null,
  );
});

test("workspace only surfaces an actionable infrastructure anomaly", () => {
  assert.deepEqual(
    reviewInfrastructureAlert(
      { ...healthyOperations, workers: [] },
      Date.parse("2026-07-19T12:00:20Z"),
    ),
    {
      tone: "danger",
      title: "审核 Worker 不可用",
      description: "当前没有健康的审核 Worker，自动验证可能无法继续。",
    },
  );
  assert.equal(
    reviewInfrastructureAlert(healthyOperations, Date.parse("2026-07-19T12:01:00Z"))?.tone,
    "warning",
  );
});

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
