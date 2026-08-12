import assert from "node:assert/strict";
import test from "node:test";

import { createNetworkApiError } from "../src/services/http/errors.js";

test("network failures expose localized guidance while retaining the browser error for diagnostics", () => {
  const browserError = new TypeError("Failed to fetch");
  const error = createNetworkApiError(browserError, {
    path: "/plugins",
    method: "GET",
    requestId: "web-test-request",
  });

  assert.equal(error.message, "网络请求失败，请检查后端服务是否已启动。");
  assert.equal(error.detail, browserError);
  assert.equal(error.status, 0);
});
