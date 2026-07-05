import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { normalizeInitialHashRoute } from "../src/lib/initial-route.js";
import { shouldClearStoredCredentials } from "../src/services/auth-session.js";
import { ApiError } from "../src/services/http/errors.js";

function locationFor(pathname: string, options: { search?: string; hash?: string } = {}) {
  const replacements: string[] = [];

  return {
    location: {
      origin: "http://market.neko.test",
      pathname,
      search: options.search ?? "",
      hash: options.hash ?? "",
      replace: (url: string) => {
        replacements.push(url);
      },
    },
    replacements,
  };
}

describe("initial hash route normalization", () => {
  it("redirects a direct OAuth callback before the React app mounts", () => {
    const { location, replacements } = locationFor("/oauth/callback", {
      search: "?code=code-1&state=state-1",
    });

    assert.equal(normalizeInitialHashRoute(location), true);
    assert.deepEqual(replacements, [
      "http://market.neko.test/#/oauth/callback?code=code-1&state=state-1",
    ]);
  });

  it("redirects direct deep links into HashRouter without touching hash URLs", () => {
    const direct = locationFor("/plugins", { search: "?search=chat" });
    assert.equal(normalizeInitialHashRoute(direct.location), true);
    assert.deepEqual(direct.replacements, ["http://market.neko.test/#/plugins?search=chat"]);

    const hashed = locationFor("/", { hash: "#/plugins?search=chat" });
    assert.equal(normalizeInitialHashRoute(hashed.location), false);
    assert.deepEqual(hashed.replacements, []);
  });
});

describe("Market auth session policy", () => {
  it("clears stored credentials only for a definite unauthorized API response", () => {
    const unauthorized = new ApiError("unauthorized", {
      status: 401,
      path: "/auth/me",
      method: "GET",
      requestId: "request-1",
    });
    const network = new ApiError("network", {
      status: 0,
      path: "/auth/me",
      method: "GET",
      requestId: "request-2",
    });
    const unavailable = new ApiError("unavailable", {
      status: 503,
      path: "/auth/me",
      method: "GET",
      requestId: "request-3",
    });

    assert.equal(shouldClearStoredCredentials(unauthorized), true);
    assert.equal(shouldClearStoredCredentials(network), false);
    assert.equal(shouldClearStoredCredentials(unavailable), false);
    assert.equal(shouldClearStoredCredentials(new Error("plain")), false);
  });
});
