import assert from "node:assert/strict";
import test from "node:test";

import {
  reviewProgressPresentation,
  reviewSubmissionStatusLabel,
  reviewSubmissionWaitLabel,
} from "../src/admin/reviewWorkspacePresentation.js";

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
    title: "自动检查未通过",
    description: "发现 2 项代码问题，请修复后提交新 revision。",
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
    title: "自动检查执行异常",
    description: "平台检查未完成，投稿者无需修改代码。",
    nextActorLabel: "下一步：管理员处理",
    tone: "danger",
    actionLabel: "重新运行系统检查",
    findingLabel: null,
  });
});

test("an idle system-attention application asks the reviewer to start the missing check", () => {
  assert.equal(reviewProgressPresentation({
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
  }).actionLabel, "运行系统检查");
});

test("selected detail falls back to the existing check matrix while progress is unavailable", () => {
  assert.deepEqual(reviewProgressPresentation({
    matrixChecks: [{
      execution_state: "idle",
      conclusion: "failed",
      finding_count: 10,
    }],
  }), {
    title: "自动检查未通过",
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
