import { copy } from "../i18n/index.js";
import {
  createBrowserAuthClient,
  type AuthSessionStore,
  type BrowserAuthClient,
  type StorageLike,
} from "@neko/auth-client";

import {
  broadcastAuthChanged,
  clearStoredRefreshToken,
  clearMarketSession,
  getStoredAccessToken,
  getStoredRefreshToken,
  storeAccessToken,
  storeRefreshToken,
} from "./auth-session.js";

const viteEnv = (import.meta as { readonly env?: Record<string, string | undefined> }).env ?? {};
const HYDRA_PUBLIC_URL = (viteEnv.VITE_ORY_HYDRA_PUBLIC_URL ?? "http://127.0.0.1:4444").replace(/\/+$/, "");
const AUTH_WEB_URL = (viteEnv.VITE_ORY_AUTH_WEB_URL ?? "http://127.0.0.1:4455").replace(/\/+$/, "");
const CLIENT_ID = viteEnv.VITE_OAUTH_CLIENT_ID ?? "neko-plugin-market-web-dev";
const SCOPES = viteEnv.VITE_OAUTH_SCOPES ?? "openid email profile offline";
const AUTH_NEXT_FALLBACK = "/";
const OAUTH_REQUEST_TIMEOUT_MS = 10_000;
const REVOKE_TIMEOUT_MS = 3_000;
const REFRESH_LOCK_NAME = "neko-plugin-market.oauth.refresh";
const REFRESH_GENERATION_KEY = "neko-plugin-market.oauth.refresh-generation";
const AUTH_NEXT_BLOCKED_PATHS = new Set([
  "/login",
  "/register",
  "/oauth/callback",
  "/logout/complete",
]);

type AuthScreen = "login" | "registration";

type StartOryLoginOptions = {
  screen?: AuthScreen;
};

type MarketLocationLike = {
  pathname?: string;
  search?: string;
  hash?: string;
};

let authClient: BrowserAuthClient | null = null;

const marketSessionStore: AuthSessionStore = {
  getAccessToken: getStoredAccessToken,
  getRefreshToken: getStoredRefreshToken,
  storeTokens(token, context) {
    if (!token.access_token) {
      throw new Error("Token response did not include access_token");
    }
    storeAccessToken(token.access_token);
    if (context?.grantType === "authorization_code") {
      clearStoredRefreshToken();
    }
    if (token.refresh_token) {
      storeRefreshToken(token.refresh_token);
    }
  },
  clear() {
    clearMarketSession({ notify: false });
  },
};

const marketRefreshCoordinator = {
  runExclusive<T>(task: () => Promise<T>) {
    if (!globalThis.navigator?.locks) {
      return Promise.reject(new Error(copy("catalog:auto.oauth.theCurrentBrowserDoesNotSupportSecureLogin")));
    }
    const generationBeforeLock = localStorage.getItem(REFRESH_GENERATION_KEY);
    const abortController = new AbortController();
    const timeout = setTimeout(() => {
      const error = new Error(copy("catalog:auto.oauth.timeoutWaitingForLoginRenewalLockPleaseTry"));
      error.name = "TimeoutError";
      abortController.abort(error);
    }, OAUTH_REQUEST_TIMEOUT_MS);
    return globalThis.navigator.locks.request<Promise<T>>(
      REFRESH_LOCK_NAME,
      { signal: abortController.signal },
      async () => {
        clearTimeout(timeout);
        const currentGeneration = localStorage.getItem(REFRESH_GENERATION_KEY);
        if (currentGeneration !== generationBeforeLock) {
          return getStoredAccessToken() as T;
        }
        const result = await task();
        const parsedGeneration = Number.parseInt(currentGeneration ?? "0", 10);
        localStorage.setItem(
          REFRESH_GENERATION_KEY,
          String(Number.isSafeInteger(parsedGeneration) ? parsedGeneration + 1 : 1),
        );
        return result;
      },
    ).then((result) => result).finally(() => clearTimeout(timeout));
  },
};

const marketTransactionStorage: StorageLike = {
  get length() {
    return sessionStorage.length;
  },
  getItem(key) {
    return sessionStorage.getItem(key);
  },
  setItem(key, value) {
    sessionStorage.setItem(key, value);
  },
  removeItem(key) {
    sessionStorage.removeItem(key);
  },
  key(index) {
    return sessionStorage.key(index);
  },
};

const marketCrypto = {
  getRandomValues: ((values: ArrayBufferView) => (
    globalThis.crypto.getRandomValues(values)
  )) as Crypto["getRandomValues"],
  get subtle() {
    return globalThis.crypto.subtle;
  },
} as Crypto;

function getAuthClient() {
  if (!authClient) {
    authClient = createBrowserAuthClient({
      authorizationServerUrl: HYDRA_PUBLIC_URL,
      clientId: CLIENT_ID,
      redirectUri: oauthRedirectUri,
      scopes: SCOPES,
      sessionStore: marketSessionStore,
      transactionStorage: marketTransactionStorage,
      transactionKeys: {
        state: "oryOAuthState",
        verifier: "oryOAuthCodeVerifier",
        continuation: "oryOAuthNext",
        prefix: "oryOAuthTx:",
      },
      oauthRequestTimeoutMs: OAUTH_REQUEST_TIMEOUT_MS,
      preserveSessionOnRefreshError: true,
      refreshCoordinator: marketRefreshCoordinator,
      localFirstRevoke: true,
      revokeTimeoutMs: REVOKE_TIMEOUT_MS,
      navigation: {
        assign: (url) => window.location.assign(url),
      },
      onSessionChanged: broadcastAuthChanged,
      runtime: {
        crypto: marketCrypto,
        fetch: (input, init) => globalThis.fetch(input, init),
        now: Date.now,
      },
    });
  }
  return authClient;
}

export function authAccountUrl() {
  const url = new URL(`${AUTH_WEB_URL}/account`);
  url.searchParams.set("intent", "market_account");
  url.searchParams.set("back_to", window.location.href);
  return url.toString();
}

export function authAuthorizationUrl(applicationCode = "market") {
  const url = new URL(`${AUTH_WEB_URL}/admin/access`);
  url.searchParams.set("app", applicationCode);
  return url.toString();
}

export function clearOrySession() {
  getAuthClient().clearSession();
}

export function clearOryOAuthState() {
  getAuthClient().clearAuthorizationState();
}

export function cancelOryAuthorization(search: string) {
  const result = getAuthClient().cancelAuthorization(search);
  return sanitizeAuthNext(result.continuation || AUTH_NEXT_FALLBACK);
}

export async function revokeMarketAuthorization() {
  await getAuthClient().revokeSession();
}

export function authRoute(screen: AuthScreen = "login", nextPath?: string | null) {
  const route = screen === "registration" ? "/register" : "/login";
  const next = sanitizeAuthNext(nextPath);
  return next === AUTH_NEXT_FALLBACK
    ? route
    : `${route}?next=${encodeURIComponent(next)}`;
}

export function currentMarketPath(location?: MarketLocationLike) {
  const source = location ?? (typeof window === "undefined" ? undefined : window.location);
  if (!source) {
    return AUTH_NEXT_FALLBACK;
  }

  const pathname = source.pathname || "/";
  const search = source.search || "";
  const hash = source.hash || "";

  if (pathname === "/" && hash.startsWith("#/")) {
    return sanitizeAuthNext(hash.slice(1));
  }

  return sanitizeAuthNext(`${pathname}${search}${hash}`);
}

export function startOryLogin(nextPath: string = "/", options: StartOryLoginOptions = {}) {
  return getAuthClient().beginAuthorization({
    screen: options.screen ?? "login",
    continuation: sanitizeAuthNext(nextPath),
  });
}

export async function completeOryCallback(search: string) {
  const result = await getAuthClient().completeCallback(search);
  return sanitizeAuthNext(result.continuation || AUTH_NEXT_FALLBACK);
}

export function oauthCallbackErrorDetail(reason: unknown) {
  const message = reason instanceof Error ? reason.message : "OAuth callback failed";
  if (message.includes("OAuth state mismatch")) {
    return copy("catalog:auto.oauth.theAuthorizationCallbackDoesNotBelongToThe");
  }
  return message;
}

export function refreshOryAccessToken() {
  return getAuthClient().refreshAccessToken();
}

function oauthRedirectUri() {
  return viteEnv.VITE_OAUTH_REDIRECT_URI?.trim() || `${window.location.origin}/oauth/callback`;
}

export function marketLogoutCompleteUrl(returnTo: string) {
  const url = new URL(window.location.origin);
  url.hash = `/logout/complete?next=${encodeURIComponent(sanitizeMarketReturnTo(returnTo))}`;
  return url.toString();
}

export function sanitizeAuthNext(nextPath?: string | null, fallback = AUTH_NEXT_FALLBACK): string {
  const safeFallback = sanitizeAuthNextFallback(fallback);
  const value = nextPath?.trim();
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) {
    return safeFallback;
  }

  try {
    const url = new URL(value, "http://market.local");
    if (url.origin !== "http://market.local") {
      return safeFallback;
    }
    if (AUTH_NEXT_BLOCKED_PATHS.has(url.pathname)) {
      return safeFallback;
    }
    return `${url.pathname}${url.search}${url.hash}` || safeFallback;
  } catch {
    return safeFallback;
  }
}

function sanitizeAuthNextFallback(fallback: string): string {
  try {
    if (
      fallback.startsWith("/")
      && !fallback.startsWith("//")
      && !fallback.startsWith("/\\")
      && !AUTH_NEXT_BLOCKED_PATHS.has(new URL(fallback, "http://market.local").pathname)
    ) {
      return fallback;
    }
  } catch {
    return AUTH_NEXT_FALLBACK;
  }
  return AUTH_NEXT_FALLBACK;
}

function sanitizeMarketReturnTo(returnTo: string) {
  try {
    const url = new URL(returnTo, window.location.origin);
    return url.origin === window.location.origin ? url.toString() : `${window.location.origin}/#/`;
  } catch {
    return `${window.location.origin}/#/`;
  }
}
