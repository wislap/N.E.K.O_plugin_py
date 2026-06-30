import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";

import {
  authAccountUrl,
  authLogoutUrl,
  clearOrySession,
  completeOryCallback,
  marketLogoutCompleteUrl,
  refreshOryAccessToken,
  startOryLogin,
} from "../src/services/oauth.js";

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

const local = new MemoryStorage();
const session = new MemoryStorage();
let assignedUrl = "";
let dispatchedEvents: string[] = [];
const originalCrypto = globalThis.crypto;

function installBrowserGlobals(origin = "http://market.neko.test") {
  assignedUrl = "";
  dispatchedEvents = [];

  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: {
      location: {
        href: `${origin}/#/current`,
        origin,
        assign: (url: string) => {
          assignedUrl = url;
        },
      },
      dispatchEvent: (event: Event) => {
        dispatchedEvents.push(event.type);
        return true;
      },
    },
  });
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: local,
  });
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: session,
  });
}

function uninstallBrowserGlobals() {
  Reflect.deleteProperty(globalThis, "window");
  Reflect.deleteProperty(globalThis, "localStorage");
  Reflect.deleteProperty(globalThis, "sessionStorage");
  Reflect.deleteProperty(globalThis, "fetch");
  Object.defineProperty(globalThis, "crypto", {
    configurable: true,
    value: originalCrypto,
  });
}

beforeEach(() => {
  local.clear();
  session.clear();
  installBrowserGlobals();
});

afterEach(() => {
  uninstallBrowserGlobals();
});

describe("Ory OAuth browser client", () => {
  it("starts Hydra authorization with PKCE, state, screen, and sanitized next path", async () => {
    await startOryLogin("https://evil.example/phish", { screen: "registration" });

    const url = new URL(assignedUrl);
    assert.equal(url.origin, "http://127.0.0.1:4444");
    assert.equal(url.pathname, "/oauth2/auth");
    assert.equal(url.searchParams.get("client_id"), "neko-plugin-market-web-dev");
    assert.equal(url.searchParams.get("response_type"), "code");
    assert.equal(url.searchParams.get("scope"), "openid email profile offline");
    assert.equal(url.searchParams.get("redirect_uri"), "http://market.neko.test/oauth/callback");
    assert.equal(url.searchParams.get("screen"), "registration");
    assert.equal(url.searchParams.get("code_challenge_method"), "S256");
    assert.equal(url.searchParams.get("state"), session.getItem("oryOAuthState"));
    assert.ok(url.searchParams.get("code_challenge"));
    assert.ok(session.getItem("oryOAuthCodeVerifier"));
    assert.equal(session.getItem("oryOAuthNext"), "/");
  });

  it("keeps S256 PKCE when SubtleCrypto is unavailable on temporary HTTP origins", async () => {
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: {
        getRandomValues(values: Uint8Array) {
          values.fill(7);
          return values;
        },
      },
    });

    await startOryLogin("/upload");

    const url = new URL(assignedUrl);
    assert.equal(url.searchParams.get("code_challenge_method"), "S256");
    assert.equal(url.searchParams.get("code_challenge"), "3Ev4DHdHPRMPoN6GukAY_pi7IUAF5qWJHRK6kURvnoE");
    assert.equal(session.getItem("oryOAuthCodeVerifier"), "BwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwc");
  });

  it("exchanges a valid callback once, stores tokens, clears transient state, and returns the next path", async () => {
    session.setItem("oryOAuthState", "expected-state");
    session.setItem("oryOAuthCodeVerifier", "verifier-1");
    session.setItem("oryOAuthNext", "/upload?draft=1");

    let tokenRequestBody = "";
    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async (_url: string, init: RequestInit) => {
        tokenRequestBody = String(init.body);
        return Response.json({
          access_token: "access-1",
          refresh_token: "refresh-1",
          token_type: "bearer",
        });
      },
    });

    const nextPath = await completeOryCallback("?code=code-1&state=expected-state");

    assert.equal(nextPath, "/upload?draft=1");
    assert.equal(local.getItem("token"), "access-1");
    assert.equal(local.getItem("refreshToken"), "refresh-1");
    assert.equal(session.getItem("oryOAuthState"), null);
    assert.equal(session.getItem("oryOAuthCodeVerifier"), null);
    assert.equal(session.getItem("oryOAuthNext"), null);
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);

    const body = new URLSearchParams(tokenRequestBody);
    assert.equal(body.get("grant_type"), "authorization_code");
    assert.equal(body.get("code"), "code-1");
    assert.equal(body.get("code_verifier"), "verifier-1");
    assert.equal(body.get("redirect_uri"), "http://market.neko.test/oauth/callback");
  });

  it("rejects mismatched callback state before contacting Hydra", async () => {
    session.setItem("oryOAuthState", "expected-state");
    session.setItem("oryOAuthCodeVerifier", "verifier-1");

    let fetchCount = 0;
    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => {
        fetchCount += 1;
        return Response.json({});
      },
    });

    await assert.rejects(
      () => completeOryCallback("?code=code-1&state=wrong-state"),
      /OAuth state mismatch/,
    );
    assert.equal(fetchCount, 0);
    assert.equal(local.getItem("token"), null);
  });

  it("deduplicates concurrent refresh-token exchanges", async () => {
    local.setItem("refreshToken", "refresh-1");

    let fetchCount = 0;
    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => {
        fetchCount += 1;
        await new Promise((resolve) => setTimeout(resolve, 10));
        return Response.json({
          access_token: "access-2",
          refresh_token: "refresh-2",
          token_type: "bearer",
        });
      },
    });

    const [first, second] = await Promise.all([
      refreshOryAccessToken(),
      refreshOryAccessToken(),
    ]);

    assert.equal(first, "access-2");
    assert.equal(second, "access-2");
    assert.equal(fetchCount, 1);
    assert.equal(local.getItem("token"), "access-2");
    assert.equal(local.getItem("refreshToken"), "refresh-2");
  });

  it("clears stale local tokens when refresh-token exchange is rejected", async () => {
    local.setItem("token", "stale-access");
    local.setItem("refreshToken", "stale-refresh");
    local.setItem("currentUser", "{}");

    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => new Response(
        JSON.stringify({ error: "invalid_grant" }),
        { status: 400, headers: { "content-type": "application/json" } },
      ),
    });

    assert.equal(await refreshOryAccessToken(), null);
    assert.equal(local.getItem("token"), null);
    assert.equal(local.getItem("refreshToken"), null);
    assert.equal(local.getItem("currentUser"), null);
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);
  });

  it("builds account and logout URLs without trusting foreign return targets", () => {
    assert.equal(
      authAccountUrl(),
      "http://127.0.0.1:4455/account?intent=market_account&return_to=http%3A%2F%2Fmarket.neko.test%2F%23%2Fcurrent",
    );
    assert.equal(
      authLogoutUrl("https://evil.example/phish"),
      "http://127.0.0.1:4455/logout?intent=market&return_to=http%3A%2F%2Fmarket.neko.test%2F%23%2Flogout%2Fcomplete%3Freturn_to%3Dhttp%253A%252F%252Fmarket.neko.test%252F%2523%252F",
    );
    assert.equal(
      authLogoutUrl("http://market.neko.test/#/my/plugins"),
      "http://127.0.0.1:4455/logout?intent=market&return_to=http%3A%2F%2Fmarket.neko.test%2F%23%2Flogout%2Fcomplete%3Freturn_to%3Dhttp%253A%252F%252Fmarket.neko.test%252F%2523%252Fmy%252Fplugins",
    );
  });

  it("builds a Market logout completion URL that only returns within Market", () => {
    assert.equal(
      marketLogoutCompleteUrl("http://market.neko.test/#/my/plugins"),
      "http://market.neko.test/#/logout/complete?return_to=http%3A%2F%2Fmarket.neko.test%2F%23%2Fmy%2Fplugins",
    );
    assert.equal(
      marketLogoutCompleteUrl("https://evil.example/phish"),
      "http://market.neko.test/#/logout/complete?return_to=http%3A%2F%2Fmarket.neko.test%2F%23%2F",
    );
  });

  it("clears local Market and transient OAuth state on logout completion", () => {
    local.setItem("token", "access-1");
    local.setItem("refreshToken", "refresh-1");
    local.setItem("currentUser", "{}");
    session.setItem("oryOAuthState", "state");
    session.setItem("oryOAuthCodeVerifier", "verifier");
    session.setItem("oryOAuthNext", "/upload");

    clearOrySession();

    assert.equal(local.getItem("token"), null);
    assert.equal(local.getItem("refreshToken"), null);
    assert.equal(local.getItem("currentUser"), null);
    assert.equal(session.getItem("oryOAuthState"), null);
    assert.equal(session.getItem("oryOAuthCodeVerifier"), null);
    assert.equal(session.getItem("oryOAuthNext"), null);
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);
  });
});
