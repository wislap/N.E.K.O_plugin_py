import assert from "node:assert/strict";
import test from "node:test";

import { ApiError } from "../src/services/http/errors.js";
import {
  duplicateSubmissionTarget,
  latestSubmissionFindings,
  presentAuthorReviewCheck,
  presentSubmissionReviewProgress,
  submissionPreparationCopy,
} from "../src/lib/submission-review-presentation.js";

test("failed Ruff check tells the author what to fix and how to submit a new revision", () => {
  const presentation = presentSubmissionReviewProgress({
    phase: "author_action",
    next_actor: "author",
    title: "自动检查未通过",
    description: "当前快照有 2 项 Ruff 问题。",
    finding_count: 2,
    findings: [{
      id: 1,
      tool: "ruff",
      rule_id: "F401",
      severity: "minor",
      target_path: "plugin.py",
      start_line: 4,
      end_line: 4,
      message: "`os` imported but unused",
    }],
  });

  assert.equal(presentation.actorLabel, "需要你处理");
  assert.equal(presentation.action, "submit_revision");
  assert.match(presentation.guidance, /修复代码并 push 新 commit/);
  assert.match(presentation.guidance, /提交更新/);
  assert.equal(presentation.findings[0]?.location, "plugin.py:4");
  assert.equal(presentation.findings[0]?.rule, "ruff/F401");
});

test("author check cards expose every check conclusion without leaking runner internals", () => {
  const failed = presentAuthorReviewCheck({
    execution_state: "idle",
    conclusion: "failed",
    finding_count: 9,
  });
  const error = presentAuthorReviewCheck({
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
  });

  assert.equal(failed.conclusionLabel, "未通过");
  assert.match(failed.summary, /9 项问题/);
  assert.equal(error.conclusionLabel, "运行异常");
  assert.match(error.summary, /无需盲目修改代码/);
  assert.doesNotMatch(error.summary, /runner|docker|workspace/i);
});

test("author check cards explain finite automatic retry progress", () => {
  const scheduled = presentAuthorReviewCheck({
    execution_state: "queued",
    conclusion: "error",
    finding_count: 0,
    attempt_count: 1,
    max_attempts: 3,
    next_retry_at: "2026-07-19T09:30:00Z",
  });
  const retrying = presentAuthorReviewCheck({
    execution_state: "running",
    conclusion: "error",
    finding_count: 0,
    attempt_count: 2,
    max_attempts: 3,
  });

  assert.match(scheduled.summary, /自动重试/);
  assert.match(scheduled.summary, /1\/3/);
  assert.match(scheduled.summary, /无需修改代码/);
  assert.match(retrying.summary, /第 2\/3 次/);
});

test("author check cards show safe GitHub diagnostics instead of generic advice", () => {
  const missing = presentAuthorReviewCheck({
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
    diagnostic_code: "workflow_missing",
    diagnostic_message: "仓库缺少标准 .github/workflows/verify.yml",
  });

  assert.equal(missing.summary, "仓库缺少标准 .github/workflows/verify.yml");
  assert.doesNotMatch(missing.summary, /runner|workspace|token/i);
});

test("runner failure tells the author not to make blind code changes", () => {
  const presentation = presentSubmissionReviewProgress({
    phase: "system_attention",
    next_actor: "reviewer",
    title: "自动检查执行异常",
    description: "拉取仓库超过时间限制。",
    finding_count: 0,
    findings: [],
  });

  assert.equal(presentation.actorLabel, "需要平台处理");
  assert.equal(presentation.action, "none");
  assert.match(presentation.guidance, /无需盲目修改代码/);
  assert.match(presentation.guidance, /管理员/);
});

test("queued and passed checks identify the next responsible party", () => {
  const checking = presentSubmissionReviewProgress({
    phase: "checking",
    next_actor: "system",
    title: "自动检查中",
    description: "任务正在运行。",
    finding_count: 0,
    findings: [],
  });
  const passed = presentSubmissionReviewProgress({
    phase: "awaiting_human",
    next_actor: "reviewer",
    title: "等待人工审核",
    description: "自动检查已通过。",
    finding_count: 0,
    findings: [],
  });

  assert.equal(checking.actorLabel, "系统处理中");
  assert.match(checking.guidance, /无需操作/);
  assert.equal(passed.actorLabel, "等待审核员");
  assert.match(passed.guidance, /自动检查已通过/);
});

test("author evidence shows only the latest run for each check", () => {
  const findings = latestSubmissionFindings([
    {
      id: 10,
      check_id: "python.ruff",
      completed_at: "2026-07-27T00:00:00Z",
      findings: [{ id: 1, tool: "ruff", rule_id: "F401", severity: "minor", message: "old" }],
    },
    {
      id: 11,
      check_id: "python.ruff",
      completed_at: "2026-07-28T00:00:00Z",
      findings: [{ id: 2, tool: "ruff", rule_id: "I001", severity: "minor", message: "current" }],
    },
  ]);

  assert.deepEqual(findings.map((finding) => finding.message), ["current"]);
});

test("duplicate submission conflict links to the existing open submission", () => {
  const structured = new ApiError("已有开放申请", {
    status: 409,
    path: "/review/submissions/drafts",
    method: "POST",
    requestId: "request-1",
    detail: {
      code: "open_submission_exists",
      message: "该仓库已有开放申请",
      submission_id: 27,
    },
  });
  const compatibleMessage = new ApiError("该仓库已有开放申请（申请 #31）", {
    status: 409,
    path: "/review/submissions/drafts",
    method: "POST",
    requestId: "request-2",
  });

  assert.deepEqual(duplicateSubmissionTarget(structured), {
    submissionId: 27,
    message: "该仓库已有开放申请",
  });
  assert.deepEqual(duplicateSubmissionTarget(compatibleMessage), {
    submissionId: 31,
    message: "该仓库已有开放申请（申请 #31）",
  });
});

test("submission instructions separate pre-review verification from post-approval release", () => {
  assert.match(submissionPreparationCopy.beforeReview, /neko-plugin check --release/);
  assert.match(submissionPreparationCopy.beforeReview, /Verify CI/);
  assert.doesNotMatch(submissionPreparationCopy.beforeReview, /git tag/);
  assert.match(submissionPreparationCopy.afterApproval, /v\\*/);
  assert.match(submissionPreparationCopy.afterApproval, /--market-release/);
  assert.match(submissionPreparationCopy.afterApproval, /\.neko-plugin/);
});
