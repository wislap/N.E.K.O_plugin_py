import assert from "node:assert/strict";
import test from "node:test";

import {
  formatReviewTimelineOccurredAt,
  presentReviewTimelineItem,
} from "../src/lib/review-timeline-presentation.js";
import type { ReviewTimelineItem } from "../src/services/reviewTimeline.js";

function timelineItem(patch: Partial<ReviewTimelineItem>): ReviewTimelineItem {
  return {
    id: "job:1:completed",
    kind: "check_completed",
    occurred_at: "2026-07-28T01:08:07.000Z",
    actor_role: "system",
    next_actor: "author",
    submission_id: 4,
    snapshot_id: 5,
    check_id: "python.ruff",
    source_id: 1,
    outcome: "failed",
    finding_count: 26,
    metadata: {},
    ...patch,
  };
}

test("投稿者时间线把检查结论翻译为明确行动提示", () => {
  assert.deepEqual(presentReviewTimelineItem(timelineItem({})), {
    title: "历史 Ruff 检查未通过",
    description: "发现 26 项检查问题",
    actorLabel: "系统",
    nextActorLabel: "下一步由投稿者处理",
    tone: "danger",
  });
});

test("当前插件验证时间线明确来自 GitHub Actions", () => {
  const presentation = presentReviewTimelineItem(timelineItem({
    check_id: "plugin.verify",
    outcome: "passed",
    finding_count: 0,
    next_actor: "reviewer",
  }));

  assert.equal(presentation.title, "GitHub Actions 验证通过");
  assert.equal(presentation.nextActorLabel, "下一步由审核员处理");
});

test("历史 Ruff 豁免在时间线中保持可辨认", () => {
  const presentation = presentReviewTimelineItem(timelineItem({
    kind: "waiver_created",
    check_id: "python.ruff",
    outcome: null,
    finding_count: null,
  }));

  assert.equal(presentation.title, "历史 Ruff 检查结果已豁免");
});

test("审核时间线显示精确到秒的发生时间", () => {
  assert.equal(
    formatReviewTimelineOccurredAt("2026-07-28T01:08:07.000Z", { timeZone: "Asia/Shanghai" }),
    "2026-07-28 09:08:07"
  );
});

test("流程结束事件不再提示投稿者继续等待", () => {
  const presentation = presentReviewTimelineItem(timelineItem({
    kind: "approved",
    actor_role: "reviewer",
    next_actor: "none",
    outcome: null,
    finding_count: null,
  }));
  assert.equal(presentation.title, "插件申请已通过");
  assert.equal(presentation.nextActorLabel, "流程已结束");
  assert.equal(presentation.tone, "success");
});
