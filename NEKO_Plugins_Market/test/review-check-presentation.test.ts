import assert from "node:assert/strict";
import test from "node:test";
import {
  reviewCheckAction,
  reviewCheckConclusionPresentation,
  reviewCheckExecutionPresentation
} from "../src/admin/reviewCheckPresentation.js";

test("check matrix distinguishes execution state from check conclusion", () => {
  assert.equal(reviewCheckExecutionPresentation("queued").label, "排队中");
  assert.equal(reviewCheckConclusionPresentation("failed").label, "未通过");
  assert.equal(reviewCheckConclusionPresentation("error").label, "运行异常");
  assert.equal(reviewCheckConclusionPresentation("waived").label, "已豁免");
  assert.equal(reviewCheckConclusionPresentation("stale").label, "结果已过期");
  assert.equal(reviewCheckConclusionPresentation(null).label, "尚无结论");
});

test("only active checks disable their per-row run action", () => {
  assert.deepEqual(reviewCheckAction("idle", null), {
    label: "运行检查",
    disabled: false
  });
  assert.deepEqual(reviewCheckAction("running", "failed"), {
    label: "检查运行中",
    disabled: true
  });
  assert.deepEqual(reviewCheckAction("idle", "failed"), {
    label: "重新运行",
    disabled: false
  });
});
