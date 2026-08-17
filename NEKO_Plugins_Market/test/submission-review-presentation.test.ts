import assert from "node:assert/strict";
import test from "node:test";

import { ApiError } from "../src/services/http/errors.js";
import {
  duplicateSubmissionTarget,
  githubActionsUrl,
  isDegradedPluginVerification,
  latestSubmissionFindings,
  presentVerificationCheck,
  presentSubmissionReviewProgress,
  submissionPreparationCopy,
  visibleAuthorReviewActions,
} from "../src/lib/submission-review-presentation.js";

test("degraded verification disposition matches the backend check boundary", () => {
  const base = {
    check_id: "plugin.verify",
    execution_state: "idle" as const,
    diagnostic_code: "workflow_missing",
  };
  assert.equal(isDegradedPluginVerification(base), true);
  assert.equal(isDegradedPluginVerification({ ...base, check_id: "another.check" }), false);
  assert.equal(isDegradedPluginVerification({ ...base, execution_state: "queued" }), false);
  assert.equal(isDegradedPluginVerification({ ...base, diagnostic_code: "workflow_failed" }), false);
});

test("submission preparation explains the author journey without internal review jargon", () => {
  const preparationCopy = submissionPreparationCopy();
  assert.match(preparationCopy.intro, /GitHub 插件仓库/);
  assert.match(preparationCopy.localCheck, /N\.E\.K\.O 本体目录/);
  assert.match(preparationCopy.localCheck, /uv run neko-plugin check --release/);
  assert.match(preparationCopy.afterSubmitIntro, /“我的插件”/);
  assert.deepEqual(preparationCopy.afterSubmit, [
    {
      title: "确认提交内容",
      description: "记录你这次提交的插件代码和展示信息",
    },
    {
      title: "自动检查插件",
      description: "检查插件结构、代码规范和打包配置",
    },
    {
      title: "审核员确认",
      description: "需要修改的内容会集中显示在“我的插件”中",
    },
    {
      title: "审核通过后发布",
      description: "按照页面提示创建正式版本并发布安装包",
    },
  ]);

  const reviewJourneyCopy = JSON.stringify(preparationCopy.afterSubmit);
  assert.doesNotMatch(reviewJourneyCopy, /commit|GitHub|降级|自动验证已启用/);

  const authorFacingCopy = JSON.stringify(preparationCopy);
  assert.doesNotMatch(authorFacingCopy, /Verify CI|增强审核|降级流程|Release asset|--market-release/);
});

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
  const failed = presentVerificationCheck({
    execution_state: "idle",
    conclusion: "failed",
    finding_count: 9,
  });
  const error = presentVerificationCheck({
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
  });
  const idle = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: null,
    finding_count: 0,
  });

  assert.equal(failed.conclusionLabel, "未通过");
  assert.match(failed.summary, /9 项问题/);
  assert.equal(error.conclusionLabel, "运行异常");
  assert.match(error.summary, /无需盲目修改代码/);
  assert.match(idle.summary, /可选增强/);
  assert.match(idle.summary, /降级为人工审核/);
  assert.doesNotMatch(idle.summary, /管理员触发/);
  assert.doesNotMatch(error.summary, /runner|docker|workspace/i);
});

test("author check cards explain finite automatic retry progress", () => {
  const scheduled = presentVerificationCheck({
    execution_state: "queued",
    conclusion: "error",
    finding_count: 0,
    attempt_count: 1,
    max_attempts: 3,
    next_retry_at: "2026-07-19T09:30:00Z",
  });
  const retrying = presentVerificationCheck({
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

test("a not-yet-run optional workflow waits only while Market is still polling", () => {
  const presentation = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "queued",
    conclusion: "error",
    finding_count: 0,
    attempt_count: 2,
    max_attempts: 3,
    next_retry_at: "2026-08-03T01:00:00Z",
    diagnostic_code: "workflow_not_run",
    diagnostic_message: "标准验证 workflow 尚未为当前 commit 运行",
  });

  assert.equal(presentation.nextActorLabel, "系统会自动处理");
  assert.match(presentation.guidance, /完成后 Market 会自动更新/);
  assert.equal(presentation.refreshAudience, "none");
  assert.doesNotMatch(presentation.summary, /workflow|commit/i);
  assert.equal(presentation.diagnosticTone, "info");
});

test("submission progress preserves an active automatic-check state", () => {
  const discovery = presentSubmissionReviewProgress({
    phase: "checking",
    next_actor: "system",
    title: "自动检查进行中",
    description: "系统正在读取检查状态。",
    diagnostic_code: "workflow_not_run",
    automated_check: {
      execution_state: "queued",
      conclusion: "error",
      finding_count: 0,
    },
  });
  const rateLimited = presentSubmissionReviewProgress({
    phase: "checking",
    next_actor: "system",
    title: "自动检查进行中",
    description: "系统正在读取检查状态。",
    diagnostic_code: "github_rate_limited",
    automated_check: {
      execution_state: "queued",
      conclusion: "error",
      finding_count: 0,
    },
  });
  const rereadingOldFailure = presentSubmissionReviewProgress({
    phase: "checking",
    next_actor: "system",
    title: "自动检查进行中",
    description: "系统正在重新读取检查状态。",
    diagnostic_code: "workflow_failed",
    automated_check: {
      execution_state: "running",
      conclusion: "failed",
      finding_count: 2,
    },
  });

  assert.equal(discovery.title, "等待 GitHub 完成自动检查");
  assert.equal(discovery.actorLabel, "系统处理中");
  assert.match(discovery.description, /Market 会自动更新结果/);
  assert.equal(rateLimited.title, "Market 正在处理 GitHub 验证状态");
  assert.equal(rateLimited.actorLabel, "系统处理中");
  assert.match(rateLimited.description, /系统会自动重试/);
  assert.equal(rereadingOldFailure.title, "正在重新读取 GitHub 验证状态");
  assert.equal(rereadingOldFailure.actorLabel, "系统处理中");
  assert.doesNotMatch(rereadingOldFailure.description, /请查看问题列表|修复后/);
});

test("author check cards show safe GitHub diagnostics instead of generic advice", () => {
  const missing = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
    diagnostic_code: "workflow_missing",
    diagnostic_message: "仓库缺少标准 .github/workflows/verify.yml",
  });

  assert.equal(missing.reviewTitle, "需要配置自动检查");
  assert.match(missing.summary, /管理员会协助配置/);
  assert.equal(missing.technicalMessage, "仓库缺少标准 .github/workflows/verify.yml");
  assert.equal(missing.label, "GitHub Actions 验证");
  assert.equal(missing.nextActorLabel, "由管理员协助，或由审核员继续人工审核");
  assert.equal(missing.executionLabel, "状态已读取");
  assert.equal(missing.conclusionLabel, "未自动验证");
  assert.equal(missing.tone, "warning");
  assert.match(missing.guidance, /作者暂时不用重复提交/);
  assert.equal(missing.refreshAudience, "none");
  assert.doesNotMatch(missing.summary, /runner|workspace|token/i);
});

test("author check cards assign GitHub verification states to the real owner", () => {
  const running = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "queued",
    conclusion: null,
    finding_count: 0,
    diagnostic_code: "workflow_running",
    diagnostic_message: "GitHub Actions 正在运行",
  });
  const rateLimited = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "queued",
    conclusion: "error",
    finding_count: 0,
    diagnostic_code: "github_rate_limited",
    diagnostic_message: "GitHub API 请求额度已用尽，系统会在额度恢复后重试",
  });
  const failed = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "failed",
    finding_count: 1,
    diagnostic_code: "workflow_failed",
    diagnostic_message: "GitHub Actions 验证未通过，请打开运行详情查看日志",
  });

  assert.equal(running.nextActorLabel, "系统会自动处理");
  assert.match(running.guidance, /不需要重复操作/);
  assert.equal(rateLimited.nextActorLabel, "下一步：Market 自动重试");
  assert.match(rateLimited.guidance, /无需修改插件代码/);
  assert.equal(failed.nextActorLabel, "需要作者处理");
  assert.match(failed.guidance, /问题列表/);
  assert.equal(failed.showAuthorRepairTools, true);
});

test("exhausted GitHub retries become an administrator action instead of endless waiting", () => {
  const exhausted = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
    attempt_count: 3,
    max_attempts: 3,
    next_retry_at: null,
    diagnostic_code: "github_unavailable",
  });
  const repositoryFixed = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
    diagnostic_code: "github_request_rejected",
  });

  assert.equal(exhausted.reviewTitle, "系统读取检查结果失败");
  assert.equal(exhausted.nextActorLabel, "由管理员协助处理");
  assert.equal(exhausted.refreshAudience, "reviewer");
  assert.equal(exhausted.refreshLabel, "重新处理");
  assert.equal(repositoryFixed.refreshAudience, "author");

  const repositoryProgress = presentSubmissionReviewProgress({
    phase: "system_attention",
    next_actor: "author",
    title: "无法读取仓库",
    description: "请检查仓库访问权限",
    diagnostic_code: "github_request_rejected",
    automated_check: {
      execution_state: "idle",
      conclusion: "error",
      finding_count: 0,
    },
  });
  assert.equal(repositoryProgress.action, "retry_check");
  assert.deepEqual(
    visibleAuthorReviewActions({
      progressAction: repositoryProgress.action,
      automaticActionCount: 1,
      feedbackActionCount: 0,
    }),
    { automaticActionCount: 1, totalActionCount: 1 },
  );
});

test("a green custom workflow is presented as an administrator-supported setup problem", () => {
  const presentation = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "failed",
    finding_count: 0,
    diagnostic_code: "workflow_not_standard",
    diagnostic_message: "Workflow 已运行，但没有调用 N.E.K.O 标准验证器",
  });

  assert.equal(presentation.reviewTitle, "自动检查配置需要更新");
  assert.equal(presentation.nextActorLabel, "由管理员协助处理");
  assert.equal(
    presentation.guidance,
    "GitHub 检查虽然显示成功，但当前检查方式不能用于插件审核。作者暂时不用修改代码或重复提交。",
  );
  assert.equal(presentation.refreshAudience, "none");
  assert.equal(presentation.showAuthorRepairTools, false);
  assert.deepEqual(presentation.actionSteps, []);
  assert.doesNotMatch(
    `${presentation.reviewTitle} ${presentation.guidance} ${presentation.summary}`,
    /Actions 验证未通过|查看日志并修复|0 项问题/,
  );

  const listProgress = presentSubmissionReviewProgress({
    phase: "author_action",
    next_actor: "author",
    title: "标准验证接入不完整",
    description: "Workflow 已运行，但没有调用 N.E.K.O 标准验证器",
    diagnostic_code: "workflow_not_standard",
    automated_check: {
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 0,
    },
  });
  assert.equal(listProgress.title, presentation.reviewTitle);
  assert.equal(listProgress.actorLabel, "需要 Market 处理");
  assert.doesNotMatch(listProgress.guidance, /修复代码/);
});

test("review status language separates platform failures from plugin failures", () => {
  const conflict = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "error",
    finding_count: 0,
    diagnostic_code: "review_evidence_conflict",
    diagnostic_message: "existing evidence identity conflicts with the current run",
  });
  const failed = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "failed",
    finding_count: 2,
    diagnostic_code: "workflow_failed",
    diagnostic_message: "ruff failed",
  });
  const passed = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "passed",
    finding_count: 0,
  });

  assert.equal(conflict.reviewTitle, "系统读取检查结果失败");
  assert.match(conflict.guidance, /不代表插件代码有问题/);
  assert.equal(conflict.nextActorLabel, "由管理员协助处理");
  assert.equal(conflict.refreshAudience, "none");
  assert.equal(conflict.technicalMessage, "existing evidence identity conflicts with the current run");
  assert.doesNotMatch(conflict.summary, /evidence|identity|run/i);

  assert.equal(failed.reviewTitle, "插件检查发现问题");
  assert.equal(failed.nextActorLabel, "需要作者处理");
  assert.equal(failed.showAuthorRepairTools, true);

  assert.equal(passed.reviewTitle, "自动检查通过");
  assert.equal(passed.nextActorLabel, "等待审核员处理");
  assert.equal(passed.refreshAudience, "none");
});

test("a waived check remains distinct from a passing check", () => {
  const waived = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "idle",
    conclusion: "waived",
    finding_count: 1,
  });

  assert.equal(waived.conclusionLabel, "已豁免");
  assert.equal(waived.reviewTitle, "自动检查未通过，但已获审核豁免");
  assert.match(waived.guidance, /原始检查结果仍然保留/);
  assert.doesNotMatch(`${waived.reviewTitle} ${waived.guidance}`, /自动检查通过/);

  const progress = presentSubmissionReviewProgress({
    phase: "awaiting_human",
    next_actor: "reviewer",
    title: "等待人工审核",
    description: "自动检查已经完成。",
    automated_check: {
      execution_state: "idle",
      conclusion: "waived",
      finding_count: 1,
    },
  });
  assert.equal(progress.title, "自动检查未通过，但已获审核豁免");
  assert.match(progress.description, /原始检查结果仍然保留/);
});

test("platform-owned automatic check states do not leak into the author's todo list", () => {
  assert.deepEqual(visibleAuthorReviewActions({
    progressAction: "none",
    automaticActionCount: 1,
    feedbackActionCount: 0,
  }), {
    automaticActionCount: 0,
    totalActionCount: 0,
  });
  assert.deepEqual(visibleAuthorReviewActions({
    progressAction: "submit_revision",
    automaticActionCount: 2,
    feedbackActionCount: 1,
  }), {
    automaticActionCount: 2,
    totalActionCount: 3,
  });
});

test("author check cards distinguish repository setup from Market API failures", () => {
  const cases = [
    ["workflow_disabled", "由管理员协助，或由审核员继续人工审核"],
    ["workflow_not_run", "由管理员协助，或由审核员继续人工审核"],
    ["github_unavailable", "由管理员协助处理"],
    ["github_request_rejected", "需要作者处理"],
    ["review_persistence_failed", "由管理员协助处理"],
  ] as const;

  for (const [diagnosticCode, nextActorLabel] of cases) {
    const presentation = presentVerificationCheck({
      check_id: "plugin.verify",
      execution_state: "idle",
      conclusion: "error",
      finding_count: 0,
      diagnostic_code: diagnosticCode,
      diagnostic_message: "安全诊断",
    });
    assert.equal(presentation.nextActorLabel, nextActorLabel);
  }
});

test("repository diagnostics override generic platform retry language", () => {
  const check = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "queued",
    conclusion: "error",
    finding_count: 0,
    attempt_count: 2,
    max_attempts: 3,
    next_retry_at: "2026-08-03T01:00:00Z",
    diagnostic_code: "workflow_not_run",
    diagnostic_message: "标准验证 workflow 尚未为当前 commit 运行",
  });
  const progress = presentSubmissionReviewProgress({
    phase: "system_attention",
    next_actor: "reviewer",
    title: "自动检查执行异常",
    description: "管理员需要处理。",
    diagnostic_code: "workflow_missing",
  });

  assert.doesNotMatch(check.summary, /workflow|commit/i);
  assert.equal(check.technicalMessage, "标准验证 workflow 尚未为当前 commit 运行");
  assert.equal(progress.title, "需要配置自动检查");
  assert.equal(progress.actorLabel, "等待审核员");
  assert.match(progress.description, /管理员会协助配置/);
  assert.equal(progress.action, "none");
});

test("initial verification state explains optional CI before reading repository status", () => {
  const presentation = presentSubmissionReviewProgress({
    phase: "system_attention",
    next_actor: "reviewer",
    title: "尚未运行自动检查",
    description: "当前快照尚无检查任务，需要审核员触发检查。",
    automated_check: {
      execution_state: "idle",
      conclusion: null,
      finding_count: 0,
    },
  });

  assert.equal(presentation.title, "等待读取仓库验证状态");
  assert.equal(presentation.actorLabel, "等待状态读取");
  assert.match(presentation.description, /当前 commit/);
  assert.match(presentation.guidance, /可选增强/);
  assert.match(presentation.guidance, /降级为人工审核/);
  assert.doesNotMatch(
    `${presentation.title} ${presentation.description} ${presentation.guidance}`,
    /管理员触发|平台检查|系统正在检查/,
  );
});

test("stale repository diagnostics do not override author review or closed phases", () => {
  const humanReview = presentSubmissionReviewProgress({
    phase: "human_review",
    next_actor: "reviewer",
    title: "人工审核中",
    description: "审核员正在检查插件内容。",
    diagnostic_code: "workflow_failed",
  });
  const closed = presentSubmissionReviewProgress({
    phase: "closed",
    next_actor: "none",
    title: "申请已通过",
    description: "本次申请已经完成。",
    diagnostic_code: "workflow_failed",
  });

  assert.equal(humanReview.title, "人工审核中");
  assert.equal(humanReview.actorLabel, "等待审核员");
  assert.equal(closed.title, "申请已通过");
  assert.equal(closed.description, "本次申请已经完成。");
  assert.equal(closed.actorLabel, "无需处理");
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
  assert.match(presentation.guidance, /接下来由谁处理/);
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
  assert.match(passed.guidance, /GitHub Actions 验证已通过/);
});

test("rechecking keeps the previous result without presenting it as current", () => {
  const check = presentVerificationCheck({
    check_id: "plugin.verify",
    execution_state: "running",
    conclusion: "passed",
    finding_count: 0,
    attempt_count: 1,
    max_attempts: 10,
  });
  const progress = presentSubmissionReviewProgress({
    phase: "checking",
    next_actor: "system",
    title: "自动检查进行中",
    description: "系统正在检查当前快照。",
    automated_check: {
      execution_state: "running",
      conclusion: "passed",
      finding_count: 0,
    },
  });

  assert.equal(check.reviewTitle, "正在重新读取 GitHub 验证状态");
  assert.equal(check.executionLabel, "重新读取中");
  assert.equal(check.conclusionLabel, "上次通过");
  assert.match(check.summary, /上次结果为通过/);
  assert.match(check.guidance, /上次结果会保留/);
  assert.equal(progress.title, "正在重新读取 GitHub 验证状态");
  assert.match(progress.description, /上次结果会保留为通过/);
  assert.match(progress.guidance, /无需重复点击/);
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
  const preparationCopy = submissionPreparationCopy();
  assert.match(preparationCopy.localCheck, /neko-plugin check --release/);
  assert.doesNotMatch(preparationCopy.localCheck, /版本标签|GitHub Release/);
  assert.match(preparationCopy.afterSubmit[3].title, /审核通过后发布/);
  assert.match(preparationCopy.afterSubmit[3].description, /正式版本/);
  assert.match(preparationCopy.afterSubmit[3].description, /安装包/);
});

test("repository Actions links normalize git suffixes and trailing slashes", () => {
  assert.equal(
    githubActionsUrl("https://github.com/alice/n.e.k.o_plugin_demo.git"),
    "https://github.com/alice/n.e.k.o_plugin_demo/actions",
  );
  assert.equal(
    githubActionsUrl("https://github.com/alice/n.e.k.o_plugin_demo/"),
    "https://github.com/alice/n.e.k.o_plugin_demo/actions",
  );
  assert.equal(githubActionsUrl("not-a-url"), null);
});
