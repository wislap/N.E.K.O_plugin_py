import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";

import {
  authAccountUrl,
  authRoute,
  cancelOryAuthorization,
  clearOrySession,
  completeOryCallback,
  currentMarketPath,
  marketLogoutCompleteUrl,
  refreshOryAccessToken,
  revokeMarketAuthorization,
  sanitizeAuthNext,
  startOryLogin,
  oauthCallbackErrorDetail,
} from "../src/services/oauth.js";
import { storeAccessToken, storeRefreshToken } from "../src/services/auth-session.js";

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

  key(index: number) {
    return [...this.values.keys()][index] ?? null;
  }

  get length() {
    return this.values.size;
  }

  clear() {
    this.values.clear();
  }
}

const local = new MemoryStorage();
const session = new MemoryStorage();
let assignedUrl = "";
let assignedUrls: string[] = [];
let dispatchedEvents: string[] = [];
let lockRequestCount = 0;
let lockTail: Promise<unknown> = Promise.resolve();
const originalCrypto = globalThis.crypto;

function installBrowserGlobals(origin = "http://market.neko.test") {
  assignedUrl = "";
  assignedUrls = [];
  dispatchedEvents = [];
  lockRequestCount = 0;
  lockTail = Promise.resolve();

  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: {
      location: {
        href: `${origin}/#/current`,
        origin,
        assign: (url: string) => {
          assignedUrl = url;
          assignedUrls.push(url);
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
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: {
      locks: {
        request<T>(
          _name: string,
          optionsOrTask: LockOptions | (() => T),
          maybeTask?: () => T,
        ) {
          lockRequestCount += 1;
          const task = typeof optionsOrTask === "function" ? optionsOrTask : maybeTask;
          assert.ok(task);
          const result = lockTail.then(task, task);
          lockTail = result.then(() => undefined, () => undefined);
          return result;
        },
      },
    },
  });
}

function uninstallBrowserGlobals() {
  Reflect.deleteProperty(globalThis, "window");
  Reflect.deleteProperty(globalThis, "localStorage");
  Reflect.deleteProperty(globalThis, "sessionStorage");
  Reflect.deleteProperty(globalThis, "navigator");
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
  it("builds auth routes from the current Market path and falls back away from auth pages", () => {
    assert.equal(
      authRoute("login", currentMarketPath({ pathname: "/plugins", search: "?search=chat", hash: "#top" })),
      "/login?next=%2Fplugins%3Fsearch%3Dchat%23top",
    );
    assert.equal(
      authRoute("registration", currentMarketPath({ pathname: "/", hash: "#/plugin/42?tab=versions" })),
      "/register?next=%2Fplugin%2F42%3Ftab%3Dversions",
    );
    assert.equal(authRoute("login", "/login?next=%2Fupload"), "/login");
    assert.equal(authRoute("login", "/oauth/callback?code=abc"), "/login");
  });

  it("sanitizes auth next targets to prevent loops and external redirects", () => {
    assert.equal(sanitizeAuthNext("/upload?draft=1"), "/upload?draft=1");
    assert.equal(sanitizeAuthNext("https://evil.example/phish"), "/");
    assert.equal(sanitizeAuthNext("//evil.example/phish"), "/");
    assert.equal(sanitizeAuthNext("/register"), "/");
    assert.equal(sanitizeAuthNext("/logout/complete?next=%2Fplugins"), "/");
    assert.equal(sanitizeAuthNext("/plugin/1", "/upload"), "/plugin/1");
    assert.equal(sanitizeAuthNext("", "/upload"), "/upload");
  });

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

  it("deduplicates concurrent authorization starts so browser navigation is not throttled", async () => {
    const [firstUrl, secondUrl] = await Promise.all([
      startOryLogin("/upload"),
      startOryLogin("/upload"),
    ]);

    assert.equal(firstUrl, secondUrl);
    assert.deepEqual(assignedUrls, [firstUrl]);
    assert.equal(session.getItem("oryOAuthNext"), "/upload");

    const state = new URL(firstUrl).searchParams.get("state");
    assert.ok(state);
    assert.ok(session.getItem(`oryOAuthTx:${state}`));
  });

  it("exchanges a valid callback once, stores tokens, clears transient state, and returns the next path", async () => {
    session.setItem("oryOAuthState", "expected-state");
    session.setItem("oryOAuthCodeVerifier", "verifier-1");
    session.setItem("oryOAuthNext", "/upload?draft=1");

    let tokenRequestBody = "";
    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async (url: string, init: RequestInit) => {
        assert.equal(url, "http://127.0.0.1:4444/oauth2/token");
        assert.equal(init.method, "POST");
        assert.deepEqual(init.headers, {
          accept: "application/json",
          "content-type": "application/x-www-form-urlencoded",
        });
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
    assert.equal(local.getItem("oryAuthSessionSource"), "ory-hydra-pkce");
    assert.equal(session.getItem("oryOAuthState"), null);
    assert.equal(session.getItem("oryOAuthCodeVerifier"), null);
    assert.equal(session.getItem("oryOAuthNext"), null);
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);

    const body = new URLSearchParams(tokenRequestBody);
    assert.equal(body.get("grant_type"), "authorization_code");
    assert.equal(body.get("code"), "code-1");
    assert.equal(body.get("code_verifier"), "verifier-1");
    assert.equal(body.get("redirect_uri"), "http://market.neko.test/oauth/callback");
    assert.equal(body.get("client_id"), "neko-plugin-market-web-dev");
  });

  it("rejects callback errors and missing callback inputs before contacting Hydra", async () => {
    let fetchCount = 0;
    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => {
        fetchCount += 1;
        return Response.json({});
      },
    });

    await assert.rejects(
      () => completeOryCallback("?error=access_denied&error_description=cancelled"),
      /access_denied: cancelled/,
    );
    await assert.rejects(() => completeOryCallback("?state=state-1"), /missing code/);

    session.setItem("oryOAuthState", "state-1");
    await assert.rejects(
      () => completeOryCallback("?code=code-1&state=state-1"),
      /code verifier is missing/,
    );
    assert.equal(fetchCount, 0);
  });

  it("returns the state-bound next path even when legacy next storage is stale", async () => {
    await startOryLogin("/plugins?search=chat");
    const state = session.getItem("oryOAuthState");
    const verifier = session.getItem("oryOAuthCodeVerifier");
    assert.ok(state);
    assert.ok(verifier);
    session.setItem("oryOAuthNext", "/upload");

    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async (_url: string, init: RequestInit) => {
        const body = new URLSearchParams(String(init.body));
        assert.equal(body.get("code_verifier"), verifier);
        return Response.json({
          access_token: "access-transaction",
          refresh_token: "refresh-transaction",
          token_type: "bearer",
        });
      },
    });

    const nextPath = await completeOryCallback(`?code=code-1&state=${encodeURIComponent(state)}`);

    assert.equal(nextPath, "/plugins?search=chat");
    assert.equal(local.getItem("token"), "access-transaction");
    assert.equal(session.getItem(`oryOAuthTx:${state}`), null);
    assert.equal(session.getItem("oryOAuthNext"), null);
  });

  it("clears an OAuth transaction after the resource owner cancels authorization", async () => {
    await startOryLogin("/upload");
    const state = session.getItem("oryOAuthState");
    assert.ok(state);
    assert.ok(session.getItem(`oryOAuthTx:${state}`));

    const retryNext = cancelOryAuthorization(`?error=access_denied&state=${encodeURIComponent(state)}`);

    assert.equal(retryNext, "/upload");
    assert.equal(session.getItem("oryOAuthState"), null);
    assert.equal(session.getItem("oryOAuthCodeVerifier"), null);
    assert.equal(session.getItem("oryOAuthNext"), null);
    assert.equal(session.getItem(`oryOAuthTx:${state}`), null);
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

  it("explains that a mismatched callback must restart in one browser context", () => {
    assert.equal(
      oauthCallbackErrorDetail(
        new Error("OAuth state mismatch; please start login again"),
      ),
      "授权回调不属于当前浏览器会话。请关闭此页面，并在同一个浏览器标签页中重新开始授权。",
    );
  });

  it("deduplicates concurrent refresh-token exchanges", async () => {
    storeRefreshToken("refresh-1");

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
    assert.deepEqual(dispatchedEvents, []);
  });

  it("runs refresh-token exchange inside the shared browser lock", async () => {
    storeRefreshToken("refresh-1");

    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => Response.json({
        access_token: "access-2",
        refresh_token: "refresh-2",
        token_type: "bearer",
      }),
    });

    assert.equal(await refreshOryAccessToken(), "access-2");
    assert.equal(lockRequestCount, 1);
  });

  it("preserves the session when the browser cannot provide a cross-tab lock", async () => {
    storeAccessToken("access-1");
    storeRefreshToken("refresh-1");
    Object.defineProperty(globalThis, "navigator", {
      configurable: true,
      value: {},
    });

    await assert.rejects(
      () => refreshOryAccessToken(),
      /不支持安全的登录续期/,
    );
    assert.equal(local.getItem("token"), "access-1");
    assert.equal(local.getItem("refreshToken"), "refresh-1");
    assert.deepEqual(dispatchedEvents, []);
  });

  it("clears stale local tokens when refresh-token exchange is rejected", async () => {
    storeAccessToken("stale-access");
    storeRefreshToken("stale-refresh");
    local.setItem("currentUser", "{}");
    session.setItem("oryOAuthState", "stale-state");
    session.setItem("oryOAuthCodeVerifier", "stale-verifier");
    session.setItem("oryOAuthNext", "/upload");
    session.setItem("oryOAuthTx:stale-state", "{}");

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
    assert.equal(session.getItem("oryOAuthState"), null);
    assert.equal(session.getItem("oryOAuthCodeVerifier"), null);
    assert.equal(session.getItem("oryOAuthNext"), null);
    assert.equal(session.getItem("oryOAuthTx:stale-state"), null);
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);
  });

  it("preserves local tokens when a successful refresh response is malformed", async () => {
    storeAccessToken("stale-access");
    storeRefreshToken("stale-refresh");

    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => new Response("not-json", { status: 200 }),
    });

    await assert.rejects(() => refreshOryAccessToken(), /not valid JSON/);
    assert.equal(local.getItem("token"), "stale-access");
    assert.equal(local.getItem("refreshToken"), "stale-refresh");
    assert.deepEqual(dispatchedEvents, []);
  });

  it("keeps local tokens when refresh fails before Hydra responds", async () => {
    storeAccessToken("access-1");
    storeRefreshToken("refresh-1");

    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => {
        throw new TypeError("network unavailable");
      },
    });

    await assert.rejects(() => refreshOryAccessToken(), /network unavailable/);
    assert.equal(local.getItem("token"), "access-1");
    assert.equal(local.getItem("refreshToken"), "refresh-1");
    assert.deepEqual(dispatchedEvents, []);
  });

  it("prunes expired and malformed OAuth transactions when authorization starts", async () => {
    session.setItem("oryOAuthTx:expired", JSON.stringify({
      verifier: "expired-verifier",
      next: "/upload",
      createdAt: Date.now() - 31 * 60 * 1000,
    }));
    session.setItem("oryOAuthTx:malformed", "not-json");

    await startOryLogin("/plugins");

    assert.equal(session.getItem("oryOAuthTx:expired"), null);
    assert.equal(session.getItem("oryOAuthTx:malformed"), null);
    const state = session.getItem("oryOAuthState");
    assert.ok(state);
    assert.ok(session.getItem(`oryOAuthTx:${state}`));
  });

  it("builds account URLs without trusting foreign return targets", () => {
    assert.equal(
      authAccountUrl(),
      "http://127.0.0.1:4455/account?intent=market_account&back_to=http%3A%2F%2Fmarket.neko.test%2F%23%2Fcurrent",
    );
  });

  it("builds a Market logout completion URL that only returns within Market", () => {
    assert.equal(
      marketLogoutCompleteUrl("http://market.neko.test/#/my/plugins"),
      "http://market.neko.test/#/logout/complete?next=http%3A%2F%2Fmarket.neko.test%2F%23%2Fmy%2Fplugins",
    );
    assert.equal(
      marketLogoutCompleteUrl("https://evil.example/phish"),
      "http://market.neko.test/#/logout/complete?next=http%3A%2F%2Fmarket.neko.test%2F%23%2F",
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

  it("revokes Market tokens locally without starting an Auth service logout", async () => {
    storeAccessToken("access-1");
    storeRefreshToken("refresh-1");
    local.setItem("currentUser", "{}");

    const revokeBodies: string[] = [];
    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async (url: string, init: RequestInit) => {
        assert.equal(url, "http://127.0.0.1:4444/oauth2/revoke");
        assert.equal(init.method, "POST");
        revokeBodies.push(String(init.body));
        return new Response(null, { status: 200 });
      },
    });

    await revokeMarketAuthorization();

    assert.equal(local.getItem("token"), null);
    assert.equal(local.getItem("refreshToken"), null);
    assert.equal(local.getItem("currentUser"), null);
    assert.equal(revokeBodies.length, 2);
    const hints = revokeBodies.map((body) => new URLSearchParams(body).get("token_type_hint")).sort();
    assert.deepEqual(hints, ["access_token", "refresh_token"]);
    assert.ok(revokeBodies.every(
      (body) => new URLSearchParams(body).get("client_id") === "neko-plugin-market-web-dev",
    ));
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);
  });

  it("clears the local session even when Hydra token revocation fails", async () => {
    storeAccessToken("access-1");
    storeRefreshToken("refresh-1");
    local.setItem("currentUser", "{}");

    Object.defineProperty(globalThis, "fetch", {
      configurable: true,
      value: async () => new Response("unavailable", { status: 503 }),
    });

    await revokeMarketAuthorization();

    assert.equal(local.getItem("token"), null);
    assert.equal(local.getItem("refreshToken"), null);
    assert.equal(local.getItem("currentUser"), null);
    assert.deepEqual(dispatchedEvents, ["auth:changed"]);
  });
});
