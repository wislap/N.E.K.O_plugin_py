import assert from "node:assert/strict";
import test from "node:test";

import {
  filterReviewQueue,
  reviewQueueBucket,
  reviewQueueBucketPresentation,
  reviewProgressPresentation,
  reviewSubmissionStatusLabel,
  reviewSubmissionWaitLabel,
} from "../src/admin/reviewWorkspacePresentation.js";

test("workspace queues describe responsibility instead of internal lifecycle", () => {
  assert.equal(reviewQueueBucket({ next_actor: "reviewer" }), "reviewer");
  assert.equal(reviewQueueBucket({ next_actor: "author" }), "author");
  assert.equal(reviewQueueBucket({ next_actor: "system" }), "system");
  assert.deepEqual(reviewQueueBucketPresentation("reviewer"), {
    label: "需要审核",
    description: "需要审核员判断或操作",
    tone: "warning",
  });
});

test("workspace preserves server order while filtering stale placeholder data", () => {
  const items = [
    {
      id: 1,
      submitted_at: "2026-07-28T03:00:00Z",
      review_progress: { next_actor: "system" as const },
    },
    {
      id: 2,
      submitted_at: "2026-07-28T02:00:00Z",
      review_progress: { next_actor: "reviewer" as const },
    },
    {
      id: 3,
      submitted_at: "2026-07-27T02:00:00Z",
      review_progress: { next_actor: "reviewer" as const },
    },
    {
      id: 4,
      submitted_at: "2026-07-26T02:00:00Z",
      review_progress: { next_actor: "author" as const },
    },
  ];

  assert.deepEqual(
    filterReviewQueue(items, "all").map((item) => item.id),
    [1, 2, 3, 4],
  );
  assert.deepEqual(
    filterReviewQueue(items, "author").map((item) => item.id),
    [4],
  );
});

test("submitted status stays neutral while review progress explains the next owner", () => {
  assert.equal(reviewSubmissionStatusLabel("submitted"), "已提交");
});

test("queue rows make the author, wait time, findings, and next owner visible", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "author_action",
      next_actor: "author",
      title: "自动检查未通过",
      description: "发现 2 项代码问题，请修复后提交新 revision。",
      automated_check: {
        execution_state: "idle",
        conclusion: "failed",
        finding_count: 2,
      },
    },
  });

  assert.deepEqual(presentation, {
    title: "GitHub Actions 验证未通过",
    description: "插件仓库的 GitHub Actions 验证未通过；等待作者修复并提交新 commit 后更新申请快照。",
    nextActorLabel: "下一步：等待作者修复 · 可接手查看",
    tone: "warning",
    actionLabel: null,
    findingLabel: "2 项发现",
  });
  assert.equal(
    reviewSubmissionWaitLabel("2026-07-27T01:00:00.000Z", new Date("2026-07-28T03:30:00.000Z")),
    "已等待 1 天 2 小时",
  );
});

test("system failures offer an explicit rerun action", () => {
  assert.deepEqual(reviewProgressPresentation({
    progress: {
      phase: "system_attention",
      next_actor: "reviewer",
      title: "自动检查执行异常",
      description: "平台检查未完成，投稿者无需修改代码。",
      automated_check: {
        execution_state: "idle",
        conclusion: "error",
        finding_count: 0,
      },
    },
  }), {
    title: "GitHub 验证状态异常",
    description: "Market 未能读取当前 commit 的可信 GitHub Actions 验证结论；请查看检查矩阵诊断后重新读取状态。",
    nextActorLabel: "下一步：管理员处理",
    tone: "danger",
    actionLabel: "重新读取验证状态",
    findingLabel: null,
  });
});

test("an idle system-attention application offers an evidence status read", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "system_attention",
      next_actor: "reviewer",
      title: "尚未运行自动检查",
      description: "管理员需要先触发检查。",
      automated_check: {
        execution_state: "idle",
        conclusion: null,
        finding_count: 0,
      },
    },
  });

  assert.equal(presentation.actionLabel, "读取验证状态");
  assert.equal(presentation.title, "等待读取仓库验证状态");
  assert.equal(presentation.nextActorLabel, "下一步：读取当前 commit 验证状态");
  assert.equal(
    presentation.description,
    "标准 Verify CI 是可选增强；请读取当前 commit 的验证状态，无运行结果时将降级为人工审核。",
  );
});

test("admin progress describes reading repository evidence instead of running checks", () => {
  const checking = reviewProgressPresentation({
    progress: {
      phase: "checking",
      next_actor: "system",
      title: "自动检查进行中",
      description: "系统正在检查当前快照。",
      automated_check: {
        execution_state: "running",
        conclusion: null,
        finding_count: 0,
      },
    },
  });
  const passed = reviewProgressPresentation({
    progress: {
      phase: "awaiting_human",
      next_actor: "reviewer",
      title: "等待人工审核",
      description: "自动检查已完成，等待审核员接手。",
      automated_check: {
        execution_state: "idle",
        conclusion: "passed",
        finding_count: 0,
      },
    },
  });

  assert.equal(
    checking.description,
    "Market 正在读取当前 commit 的 GitHub Actions 验证证据，你暂时无需操作。",
  );
  assert.equal(
    passed.description,
    "当前 commit 的 GitHub Actions 验证已通过，可以进入人工审核。",
  );
  assert.doesNotMatch(`${checking.description} ${passed.description}`, /系统正在检查|自动检查/);
});

test("missing optional workflow degrades to manual review", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "degraded_review",
      next_actor: "reviewer",
      title: "已降级为人工审核",
      description: "插件仓库未启用标准 Verify CI。",
      automated_check: {
        execution_state: "idle",
        conclusion: "error",
        finding_count: 0,
      },
    },
    matrixChecks: [{
      check_id: "plugin.verify",
      execution_state: "idle",
      conclusion: "error",
      finding_count: 0,
      diagnostic_code: "workflow_missing",
      diagnostic_message: "仓库缺少标准 .github/workflows/verify.yml",
    }],
  });

  assert.equal(presentation.title, "未接入标准 GitHub Actions");
  assert.equal(presentation.nextActorLabel, "下一步：审核员人工审核");
  assert.match(presentation.description, /降级为人工审核/);
  assert.equal(presentation.actionLabel, null);
});

test("queue progress keeps degraded review visible before matrix details load", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "degraded_review",
      next_actor: "reviewer",
      title: "已降级为人工审核",
      description: "插件仓库未启用标准 Verify CI；没有 GitHub Actions 验证背书。",
      automated_check: {
        execution_state: "idle",
        conclusion: "error",
        finding_count: 0,
      },
    },
  });

  assert.equal(presentation.title, "未自动验证 · 人工审核");
  assert.equal(presentation.nextActorLabel, "下一步：审核员人工核对");
  assert.match(presentation.description, /没有 GitHub Actions 验证背书/);
});

test("selected detail falls back to the existing check matrix while progress is unavailable", () => {
  assert.deepEqual(reviewProgressPresentation({
    matrixChecks: [{
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 10,
    }],
  }), {
    title: "GitHub Actions 验证未通过",
    description: "发现 10 项问题。等待作者修复后提交新版本，也可以先接手查看详情。",
    nextActorLabel: "下一步：等待作者修复 · 可接手查看",
    tone: "warning",
    actionLabel: null,
    findingLabel: "10 项发现",
  });
});

test("passed checks clearly hand the application to a human reviewer", () => {
  assert.equal(reviewProgressPresentation({
    progress: {
      phase: "awaiting_human",
      next_actor: "reviewer",
      title: "自动检查已通过",
      description: "当前快照可以进入人工审核。",
      automated_check: {
        execution_state: "idle",
        conclusion: "passed",
        finding_count: 0,
      },
    },
  }).nextActorLabel, "下一步：可接手人工审核");
});

test("final application state is not replaced by a historical verification diagnostic", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "closed",
      next_actor: "none",
      title: "申请已关闭",
      description: "审核流程已经结束。",
    },
    matrixChecks: [{
      check_id: "plugin.verify",
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 1,
      diagnostic_code: "workflow_failed",
      diagnostic_message: "GitHub Actions 验证未通过",
    }],
  });

  assert.equal(presentation.title, "申请已关闭");
  assert.equal(presentation.nextActorLabel, "流程已结束");
});
