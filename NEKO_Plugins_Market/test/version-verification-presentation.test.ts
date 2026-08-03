import assert from "node:assert/strict";
import test from "node:test";

import { presentVersionVerification } from "../src/lib/version-verification-presentation.js";

test("versions with standard Action evidence are explicitly verified", () => {
  assert.deepEqual(
    presentVersionVerification("passed", "标准 GitHub Actions 发布证据已通过校验"),
    {
      label: "GitHub Actions 已验证",
      description: "标准 GitHub Actions 发布证据已通过校验",
      tone: "success",
    },
  );
});

test("legacy releases remain publishable but visibly unverified", () => {
  assert.deepEqual(
    presentVersionVerification("unverified", "未提供标准 GitHub Actions 发布证据"),
    {
      label: "未自动验证",
      description: "未提供标准 GitHub Actions 发布证据",
      tone: "warning",
    },
  );
});
