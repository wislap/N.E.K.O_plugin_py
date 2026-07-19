import assert from "node:assert/strict";
import test from "node:test";
import {
  reviewCheckAction,
  reviewCheckStateLabel
} from "../src/admin/reviewCheckPresentation.js";

test("check matrix distinguishes execution state from check conclusion", () => {
  assert.equal(reviewCheckStateLabel("queued"), "排队中");
  assert.equal(reviewCheckStateLabel("failed"), "未通过");
  assert.equal(reviewCheckStateLabel("error"), "运行异常");
  assert.equal(reviewCheckStateLabel("waived"), "已豁免");
  assert.equal(reviewCheckStateLabel("stale"), "结果已过期");
});

test("only active checks disable their per-row run action", () => {
  assert.deepEqual(reviewCheckAction("not_started"), {
    label: "运行检查",
    disabled: false
  });
  assert.deepEqual(reviewCheckAction("running"), {
    label: "检查运行中",
    disabled: true
  });
  assert.deepEqual(reviewCheckAction("failed"), {
    label: "重新运行",
    disabled: false
  });
});
