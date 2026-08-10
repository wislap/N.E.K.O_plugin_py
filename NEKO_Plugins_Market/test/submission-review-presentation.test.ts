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
  assert.match(submissionPreparationCopy.intro, /GitHub 插件仓库/);
  assert.match(submissionPreparationCopy.localCheck, /N\.E\.K\.O 本体目录/);
  assert.match(submissionPreparationCopy.localCheck, /uv run neko-plugin check --release/);
  assert.match(submissionPreparationCopy.afterSubmitIntro, /“我的插件”/);
  assert.deepEqual(submissionPreparationCopy.afterSubmit, [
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

  const reviewJourneyCopy = JSON.stringify(submissionPreparationCopy.afterSubmit);
  assert.doesNotMatch(reviewJourneyCopy, /commit|GitHub|降级|自动验证已启用/);

  const authorFacingCopy = JSON.stringify(submissionPreparationCopy);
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

  assert.equal(presentation.nextActorLabel, "下一步：等待 Market 完成状态读取");
  assert.match(presentation.guidance, /读取周期结束后.*降级为人工审核/);
  assert.match(presentation.summary, /第 2\/3 次读取/);
  assert.match(presentation.summary, /转人工审核/);
  assert.equal(presentation.diagnosticTone, "info");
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

  assert.equal(missing.summary, "仓库缺少标准 .github/workflows/verify.yml");
  assert.equal(missing.label, "GitHub Actions 验证");
  assert.equal(missing.nextActorLabel, "下一步：审核员人工审核");
  assert.equal(missing.executionLabel, "状态已读取");
  assert.equal(missing.conclusionLabel, "未自动验证");
  assert.equal(missing.tone, "warning");
  assert.match(missing.guidance, /不是强制要求/);
  assert.match(missing.guidance, /降级为人工审核/);
  assert.equal(missing.refreshLabel, "重新读取验证状态");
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

  assert.equal(running.nextActorLabel, "下一步：等待插件仓库 Verify CI");
  assert.match(running.guidance, /运行在插件仓库/);
  assert.equal(rateLimited.nextActorLabel, "下一步：Market 自动重试");
  assert.match(rateLimited.guidance, /无需修改插件代码/);
  assert.equal(failed.nextActorLabel, "下一步：作者查看日志并修复");
  assert.match(failed.guidance, /提交新的 commit/);
});

test("a green custom workflow is presented as a trust-contract problem", () => {
  const presentation = presentVerificationCheck({
    check_id: "plugin.verify",
    plugin_id: "store_search",
    execution_state: "idle",
    conclusion: "failed",
    finding_count: 0,
    diagnostic_code: "workflow_not_standard",
    diagnostic_message: "Workflow 已运行，但没有调用 N.E.K.O 标准验证器",
  });

  assert.equal(presentation.reviewTitle, "Actions 已运行，但不是 Market 标准验证");
  assert.equal(presentation.nextActorLabel, "下一步：作者接入标准验证 job");
  assert.equal(presentation.findingSummary, "验证契约异常（不是代码扫描失败）");
  assert.equal(presentation.refreshRequiresRevision, true);
  assert.deepEqual(presentation.actionSteps, [
    "在现有 verify.yml 中新增或替换 market_verify job；保留已有自定义 jobs",
    "push 新 commit，并等待 Verify N.E.K.O Plugin 运行完成",
    "回到原申请提交绑定新 commit 的 Revision，再重新读取验证状态",
  ]);
  assert.match(
    presentation.workflowTemplate ?? "",
    /uses: Project-N-E-K-O\/N\.E\.K\.O\/.github\/workflows\/plugin-market-verify\.yml@main/,
  );
  assert.match(presentation.workflowTemplate ?? "", /plugin-id: store_search/);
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
  assert.match(listProgress.guidance, /标准验证器/);
  assert.doesNotMatch(listProgress.guidance, /修复代码/);
});

test("author check cards distinguish repository setup from Market API failures", () => {
  const cases = [
    ["workflow_disabled", "下一步：审核员人工审核"],
    ["workflow_not_run", "下一步：审核员人工审核"],
    ["github_unavailable", "下一步：Market 自动重试"],
    ["github_request_rejected", "下一步：确认仓库访问状态"],
    ["review_persistence_failed", "下一步：Market 管理员处理"],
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

  assert.match(check.summary, /标准验证 workflow 尚未为当前 commit 运行/);
  assert.match(check.summary, /第 2\/3 次读取/);
  assert.match(check.summary, /转人工审核/);
  assert.doesNotMatch(check.summary, /平台运行问题/);
  assert.equal(progress.title, "未接入标准 GitHub Actions");
  assert.equal(progress.actorLabel, "等待审核员");
  assert.match(progress.description, /降级为人工审核/);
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
  assert.match(presentation.guidance, /责任归属/);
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
  assert.match(progress.description, /上次通过结果暂时保留/);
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
  assert.match(submissionPreparationCopy.localCheck, /neko-plugin check --release/);
  assert.doesNotMatch(submissionPreparationCopy.localCheck, /版本标签|GitHub Release/);
  assert.match(submissionPreparationCopy.afterSubmit[3].title, /审核通过后发布/);
  assert.match(submissionPreparationCopy.afterSubmit[3].description, /正式版本/);
  assert.match(submissionPreparationCopy.afterSubmit[3].description, /安装包/);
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
