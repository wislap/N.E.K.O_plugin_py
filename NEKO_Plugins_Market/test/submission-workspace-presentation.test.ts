import assert from "node:assert/strict";
import test from "node:test";

import {
  filterSubmissionActivityGroups,
  filterSubmissionChecks,
  filterSubmissionFeedback,
  mergeSubmissionActivityGroups,
  validateSubmissionRevisionDraft,
} from "../src/lib/submission-workspace-presentation.js";

const activityGroups = [
  {
    id: "important-comment",
    importance: "important" as const,
    kind: "commented" as const,
    actor_role: "reviewer" as const,
    started_at: "2026-08-04T12:00:00Z",
    ended_at: "2026-08-04T12:00:00Z",
    raw_count: 1,
    items: [
      {
        id: "event:1",
        kind: "commented" as const,
        occurred_at: "2026-08-04T12:00:00Z",
        actor_role: "reviewer" as const,
        next_actor: "author" as const,
        submission_id: 17,
        source_id: 1,
        metadata: {},
      },
    ],
  },
  {
    id: "technical-refresh",
    importance: "technical" as const,
    kind: "check_started" as const,
    actor_role: "system" as const,
    started_at: "2026-08-04T11:00:00Z",
    ended_at: "2026-08-04T11:05:00Z",
    raw_count: 8,
    items: [
      {
        id: "job:8:started",
        kind: "check_started" as const,
        occurred_at: "2026-08-04T11:05:00Z",
        actor_role: "system" as const,
        submission_id: 17,
        check_id: "plugin.verify",
        source_id: 8,
        metadata: {},
      },
    ],
  },
];

test("activity defaults to milestones while technical groups remain searchable", () => {
  assert.deepEqual(
    filterSubmissionActivityGroups(activityGroups, {
      preset: "important",
      query: "",
    }).map((group) => group.id),
    ["important-comment"],
  );
  assert.deepEqual(
    filterSubmissionActivityGroups(activityGroups, {
      preset: "all",
      query: "GitHub Actions",
    }).map((group) => group.id),
    ["technical-refresh"],
  );
  assert.deepEqual(
    filterSubmissionActivityGroups(activityGroups, {
      preset: "mine",
      query: "",
    }).map((group) => group.id),
    ["important-comment"],
  );
});

test("activity pages regroup one repeated result stream across the cursor boundary", () => {
  const newer = activityGroups[1];
  const older = {
    ...activityGroups[1],
    id: "technical-refresh-older",
    started_at: "2026-08-04T10:55:00Z",
    ended_at: "2026-08-04T10:55:00Z",
    raw_count: 1,
    items: [
      {
        ...activityGroups[1].items[0],
        id: "job:7:started",
        occurred_at: "2026-08-04T10:55:00Z",
        source_id: 7,
      },
    ],
  };

  const merged = mergeSubmissionActivityGroups([newer], [older]);

  assert.equal(merged.length, 1);
  assert.equal(merged[0].raw_count, 2);
  assert.deepEqual(
    merged[0].items.map((item) => item.id),
    ["job:7:started", "job:8:started"],
  );
});

test("automatic checks default to non-passing results and search by diagnostic", () => {
  const checks = [
    {
      check_id: "plugin.verify",
      label: "插件验证",
      conclusion: "passed" as const,
      diagnostic_message: null,
    },
    {
      check_id: "python.ruff",
      label: "Ruff",
      conclusion: "failed" as const,
      diagnostic_message: "F821 未定义变量",
      search_text: "plugin/main.py:8 ruff/F401 导入的模块未使用",
    },
  ];
  assert.deepEqual(
    filterSubmissionChecks(checks, { mode: "attention", query: "" }).map(
      (item) => item.check_id,
    ),
    ["python.ruff"],
  );
  assert.deepEqual(
    filterSubmissionChecks(checks, { mode: "all", query: "F821" }).map(
      (item) => item.check_id,
    ),
    ["python.ruff"],
  );
  assert.deepEqual(
    filterSubmissionChecks(checks, {
      mode: "attention",
      query: "plugin/main.py",
    }).map((item) => item.check_id),
    ["python.ruff"],
  );
  assert.deepEqual(
    filterSubmissionChecks(checks, { mode: "attention", query: "F401" }).map(
      (item) => item.check_id,
    ),
    ["python.ruff"],
  );
});

test("review feedback separates current tasks from history and searches visible labels", () => {
  const feedback = [
    {
      id: 1,
      body: "请补充定位权限说明",
      target_ref: "README.md",
      is_resolved: false,
      is_current_action: true,
      disposition: "current_action" as const,
      search_text: "Revision 2 重要问题 安全",
    },
    {
      id: 2,
      body: "许可证已经确认",
      target_ref: null,
      is_resolved: true,
      is_current_action: false,
      disposition: "resolved" as const,
      search_text: "Revision 1 一般建议 协议",
    },
    {
      id: 3,
      body: "旧版本仍保留的建议",
      target_ref: "plugin.py",
      is_resolved: false,
      is_current_action: false,
      disposition: "historical" as const,
      search_text: "Revision 1 一般建议 代码",
    },
    {
      id: 4,
      body: "新版本已提交，等待审核员复核",
      target_ref: "README.md",
      is_resolved: false,
      is_current_action: false,
      disposition: "awaiting_recheck" as const,
      search_text: "Revision 2 待复核 文档",
    },
  ];
  assert.deepEqual(
    filterSubmissionFeedback(feedback, {
      mode: "current",
      query: "",
    }).map((item) => item.id),
    [1],
  );
  assert.deepEqual(
    filterSubmissionFeedback(feedback, {
      mode: "awaiting_recheck",
      query: "",
    }).map((item) => item.id),
    [4],
  );
  assert.deepEqual(
    filterSubmissionFeedback(feedback, {
      mode: "resolved",
      query: "",
    }).map((item) => item.id),
    [2],
  );
  assert.deepEqual(
    filterSubmissionFeedback(feedback, {
      mode: "historical",
      query: "",
    }).map((item) => item.id),
    [3],
  );
  assert.deepEqual(
    filterSubmissionFeedback(feedback, {
      mode: "all",
      query: "安全",
    }).map((item) => item.id),
    [1],
  );
});

test("revision submission accepts either code or metadata changes with an explanation", () => {
  const currentCommit = "a".repeat(40);
  assert.deepEqual(
    validateSubmissionRevisionDraft({
      note: "",
      resolvedCommit: currentCommit,
      currentCommit,
      submittedRef: "main",
      currentRef: "main",
      metadataChanged: false,
    }),
    {
      canSubmit: false,
      issues: ["请说明本次修复内容", "请至少修改这次送审的代码或投稿信息"],
    },
  );
  assert.equal(
    validateSubmissionRevisionDraft({
      note: "修复未使用的导入",
      resolvedCommit: "not-a-sha",
      currentCommit,
      submittedRef: "main",
      currentRef: "main",
      metadataChanged: false,
    }).issues[0],
    "请输入完整的 40 位 commit SHA",
  );
  assert.deepEqual(
    validateSubmissionRevisionDraft({
      note: "只修正投稿描述",
      resolvedCommit: currentCommit,
      currentCommit,
      submittedRef: "main",
      currentRef: "main",
      metadataChanged: true,
    }),
    { canSubmit: true, issues: [] },
  );
  assert.deepEqual(
    validateSubmissionRevisionDraft({
      note: "修复未使用的导入",
      resolvedCommit: "b".repeat(40),
      currentCommit,
      submittedRef: "main",
      currentRef: "main",
      metadataChanged: false,
    }),
    { canSubmit: true, issues: [] },
  );
});
