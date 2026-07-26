import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";

import { cleanOAuthCallbackUrl, normalizeInitialHashRoute } from "../src/lib/initial-route.js";
import {
  clearMarketSession,
  getStoredAccessToken,
  getStoredCurrentUser,
  getStoredRefreshToken,
  isMarketIdentityConflict,
  isMarketSessionChangeStorageKey,
  shouldClearStoredCredentials,
  storeAccessToken,
  storeCurrentUser,
  storeRefreshToken,
} from "../src/services/auth-session.js";
import { ApiError } from "../src/services/http/errors.js";

class MemoryStorage {
  private readonly values = new Map<string, string>();

  getItem(key: string) {
    return this.values.get(key) ?? null;
  }

  setItem(key: string, value: string) {
    this.values.set(key, value);
  }

  removeItem(key: string) {
    this.values.delete(key);
  }

  clear() {
    this.values.clear();
  }
}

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

  it("builds a clean callback URL that does not retain OAuth credentials", () => {
    assert.equal(
      cleanOAuthCallbackUrl({ origin: "https://market.neko.test" }),
      "https://market.neko.test/#/oauth/callback",
    );
  });
});

describe("Market auth session policy", () => {
  afterEach(() => {
    Reflect.deleteProperty(globalThis, "localStorage");
  });

  it("clears stored credentials when the token is unauthorized or cannot map to a Market user", () => {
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
    const identityConflict = new ApiError("identity conflict", {
      status: 409,
      path: "/auth/me",
      method: "GET",
      requestId: "request-4",
    });
    const unrelatedConflict = new ApiError("review conflict", {
      status: 409,
      path: "/admin/review/cases/1",
      method: "POST",
      requestId: "request-5",
    });

    assert.equal(shouldClearStoredCredentials(unauthorized), true);
    assert.equal(shouldClearStoredCredentials(identityConflict), true);
    assert.equal(isMarketIdentityConflict(identityConflict), true);
    assert.equal(shouldClearStoredCredentials(unrelatedConflict), false);
    assert.equal(isMarketIdentityConflict(unrelatedConflict), false);
    assert.equal(shouldClearStoredCredentials(network), false);
    assert.equal(shouldClearStoredCredentials(unavailable), false);
    assert.equal(shouldClearStoredCredentials(new Error("plain")), false);
  });

  it("reacts to one storage event per token update instead of every cached field", () => {
    assert.equal(isMarketSessionChangeStorageKey("token"), true);
    assert.equal(isMarketSessionChangeStorageKey(null), true);
    assert.equal(isMarketSessionChangeStorageKey("refreshToken"), false);
    assert.equal(isMarketSessionChangeStorageKey("oryAuthSessionSource"), false);
    assert.equal(isMarketSessionChangeStorageKey("currentUser"), false);
  });

  it("ignores legacy tokens that were not written by the Ory callback", () => {
    const storage = new MemoryStorage();
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: storage,
    });

    storage.setItem("token", "legacy-market-token");
    storage.setItem("refreshToken", "legacy-refresh-token");
    storage.setItem("currentUser", JSON.stringify({ username: "legacy" }));

    assert.equal(getStoredAccessToken(), null);
    assert.equal(getStoredRefreshToken(), null);
    assert.equal(getStoredCurrentUser(), null);
    assert.equal(storage.getItem("token"), null);
    assert.equal(storage.getItem("refreshToken"), null);
  });

  it("keeps tokens that were stored by the Ory callback", () => {
    const storage = new MemoryStorage();
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: storage,
    });

    storeAccessToken("ory-access-token");
    storeRefreshToken("ory-refresh-token");
    storeCurrentUser({ username: "neko" });

    assert.equal(getStoredAccessToken(), "ory-access-token");
    assert.equal(getStoredRefreshToken(), "ory-refresh-token");
    assert.match(getStoredCurrentUser() ?? "", /neko/);

    clearMarketSession({ notify: false });
    assert.equal(getStoredAccessToken(), null);
    assert.equal(getStoredRefreshToken(), null);
  });
});
