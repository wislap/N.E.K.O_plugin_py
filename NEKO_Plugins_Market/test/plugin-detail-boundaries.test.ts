import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  resolvePluginDetailPermissions,
} from "../src/features/plugin-detail/usePluginDetailPermissions.js";
import {
  canRetryRequest,
  throwIfAborted,
} from "../src/services/http/request-policy.js";
import type { CurrentUser } from "../src/services/types.js";

function user(overrides: Partial<CurrentUser> = {}): CurrentUser {
  return {
    id: 7,
    username: "alice",
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    email_verified: true,
    permissions: [],
    ...overrides,
  };
}

describe("plugin detail boundaries", () => {
  it("keeps author and admin permissions independent", () => {
    assert.deepEqual(resolvePluginDetailPermissions(null, 7), {
      canAuthorManage: false,
      isAdmin: false,
    });
    assert.deepEqual(resolvePluginDetailPermissions(user(), 7), {
      canAuthorManage: true,
      isAdmin: false,
    });
    assert.deepEqual(resolvePluginDetailPermissions(user({ id: 8, permissions: ["plugin:manage"] }), 7), {
      canAuthorManage: false,
      isAdmin: true,
    });
    assert.deepEqual(resolvePluginDetailPermissions(user({ permissions: ["plugin:manage"] }), 7), {
      canAuthorManage: true,
      isAdmin: true,
    });
  });

  it("does not retry a request after its signal is aborted", () => {
    const controller = new AbortController();
    assert.equal(canRetryRequest(controller.signal), true);
    controller.abort();
    assert.equal(canRetryRequest(controller.signal), false);
    assert.throws(
      () => throwIfAborted(controller.signal),
      (error: unknown) => error === controller.signal.reason,
    );
  });

  it("allows requests without a signal to continue", () => {
    assert.equal(canRetryRequest(undefined), true);
    assert.doesNotThrow(() => throwIfAborted(undefined));
  });
});
