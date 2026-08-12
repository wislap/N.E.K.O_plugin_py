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
    title: "插件检查发现问题",
    description: "自动检查发现了具体问题。请查看问题列表，修复后提交新版本。",
    nextActorLabel: "需要作者处理",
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
    title: "系统读取检查结果失败",
    description: "这是 Market 的处理异常，不代表插件代码有问题。作者暂时无需修改或重新提交。",
    nextActorLabel: "由管理员协助处理",
    tone: "danger",
    actionLabel: "重新处理",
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
  assert.equal(presentation.title, "尚未获取自动检查状态");
  assert.equal(presentation.nextActorLabel, "由管理员协助，或由审核员继续人工审核");
  assert.equal(
    presentation.description,
    "当前版本还没有检查结果。审核员可以读取状态；如果仓库未配置自动检查，可以继续人工审核。",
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
    "Market 正在读取当前 commit 的 GitHub Actions 验证状态，你暂时无需操作。",
  );
  assert.equal(
    passed.description,
    "当前版本已通过自动检查，正在等待审核员开始人工审核。",
  );
  assert.doesNotMatch(`${checking.description} ${passed.description}`, /系统正在检查/);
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

  assert.equal(presentation.title, "需要配置自动检查");
  assert.equal(presentation.nextActorLabel, "由管理员协助，或由审核员继续人工审核");
  assert.match(presentation.description, /管理员会协助配置/);
  assert.equal(presentation.actionLabel, "接手人工审核");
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

  assert.equal(presentation.title, "需要配置自动检查");
  assert.equal(presentation.nextActorLabel, "由管理员协助，或由审核员继续人工审核");
  assert.match(presentation.description, /作者暂时不用重复提交/);
});

test("queue progress keeps configuration responsibility with reviewers before matrix details load", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "system_attention",
      next_actor: "reviewer",
      title: "标准验证接入不完整",
      description: "Workflow 没有调用标准验证器。",
      diagnostic_code: "workflow_not_standard",
      automated_check: {
        execution_state: "idle",
        conclusion: "failed",
        finding_count: 0,
      },
    },
  });

  assert.equal(presentation.title, "自动检查配置需要更新");
  assert.equal(presentation.nextActorLabel, "由管理员协助处理");
  assert.match(presentation.description, /作者暂时不用修改代码或重复提交/);
});

test("dangerous diagnostics keep their severity in the reviewer workspace", () => {
  const presentation = reviewProgressPresentation({
    progress: {
      phase: "system_attention",
      next_actor: "reviewer",
      title: "自动检查配置需要更新",
      description: "证据与当前 commit 不匹配。",
      diagnostic_code: "workflow_evidence_mismatch",
      automated_check: {
        execution_state: "idle",
        conclusion: "failed",
        finding_count: 0,
      },
    },
    matrixChecks: [{
      check_id: "plugin.verify",
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 0,
      diagnostic_code: "workflow_evidence_mismatch",
      diagnostic_message: "Market 验证证据与当前 commit 不匹配",
    }],
  });

  assert.equal(presentation.tone, "danger");

  const invalidEvidence = reviewProgressPresentation({
    progress: {
      phase: "system_attention",
      next_actor: "reviewer",
      title: "自动检查配置需要更新",
      description: "证据文件无效或损坏。",
      diagnostic_code: "workflow_evidence_invalid",
      automated_check: {
        execution_state: "idle",
        conclusion: "failed",
        finding_count: 0,
      },
    },
    matrixChecks: [{
      check_id: "plugin.verify",
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 0,
      diagnostic_code: "workflow_evidence_invalid",
    }],
  });
  assert.equal(invalidEvidence.tone, "danger");
});

test("selected detail falls back to the existing check matrix while progress is unavailable", () => {
  assert.deepEqual(reviewProgressPresentation({
    matrixChecks: [{
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 10,
    }],
  }), {
    title: "插件检查发现问题",
    description: "自动检查发现了具体问题。请查看问题列表，修复后提交新版本。",
    nextActorLabel: "需要作者处理",
    tone: "warning",
    actionLabel: null,
    findingLabel: "10 项发现",
  });
});

test("passed checks clearly hand the application to a human reviewer", () => {
  const presentation = reviewProgressPresentation({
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
  });
  assert.equal(presentation.nextActorLabel, "等待审核员处理");
  assert.equal(presentation.actionLabel, "接手人工审核");
  assert.equal(presentation.tone, "success");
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
