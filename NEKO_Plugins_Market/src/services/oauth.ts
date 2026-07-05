const viteEnv = (import.meta as { readonly env?: Record<string, string | undefined> }).env ?? {};
const HYDRA_PUBLIC_URL = (viteEnv.VITE_ORY_HYDRA_PUBLIC_URL ?? "http://127.0.0.1:4444").replace(/\/+$/, "");
const AUTH_WEB_URL = (viteEnv.VITE_ORY_AUTH_WEB_URL ?? "http://127.0.0.1:4455").replace(/\/+$/, "");
const CLIENT_ID = viteEnv.VITE_OAUTH_CLIENT_ID ?? "neko-plugin-market-web-dev";
const SCOPES = viteEnv.VITE_OAUTH_SCOPES ?? "openid email profile offline";
const STATE_KEY = "oryOAuthState";
const VERIFIER_KEY = "oryOAuthCodeVerifier";
const NEXT_KEY = "oryOAuthNext";
const TX_PREFIX = "oryOAuthTx:";
const AUTH_NEXT_FALLBACK = "/";
const AUTH_NEXT_BLOCKED_PATHS = new Set([
  "/login",
  "/register",
  "/oauth/callback",
  "/logout/complete",
]);
let refreshInFlight: Promise<string | null> | null = null;
let authorizationStartInFlight: Promise<string> | null = null;

type AuthScreen = "login" | "registration";

type StartOryLoginOptions = {
  screen?: AuthScreen;
};

type TokenResponse = {
  access_token?: string;
  refresh_token?: string;
  token_type?: string;
  expires_in?: number;
  scope?: string;
};

type PkceChallenge = {
  method: "S256";
  value: string;
};

type OAuthTransaction = {
  verifier: string;
  next: string;
  createdAt: number;
};

type MarketLocationLike = {
  pathname?: string;
  search?: string;
  hash?: string;
};

export function authAccountUrl() {
  const url = new URL(`${AUTH_WEB_URL}/account`);
  url.searchParams.set("intent", "market_account");
  url.searchParams.set("back_to", window.location.href);
  return url.toString();
}

export function clearOrySession() {
  localStorage.removeItem("token");
  localStorage.removeItem("refreshToken");
  localStorage.removeItem("currentUser");
  clearOryOAuthState();
  window.dispatchEvent(new Event("auth:changed"));
}

export function clearOryOAuthState() {
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  sessionStorage.removeItem(NEXT_KEY);
  clearOAuthTransactions();
}

export function cancelOryAuthorization(search: string) {
  const params = new URLSearchParams(search);
  const state = params.get("state");
  const transaction = readOAuthTransaction(state);
  const nextPath = transaction?.next ?? sessionStorage.getItem(NEXT_KEY) ?? AUTH_NEXT_FALLBACK;

  removeOAuthTransaction(state);
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  sessionStorage.removeItem(NEXT_KEY);

  return sanitizeAuthNext(nextPath);
}

export async function revokeMarketAuthorization() {
  const accessToken = localStorage.getItem("token");
  const refreshToken = localStorage.getItem("refreshToken");

  await Promise.allSettled([
    accessToken ? revokeOryToken(accessToken, "access_token") : undefined,
    refreshToken ? revokeOryToken(refreshToken, "refresh_token") : undefined,
  ]);

  clearOrySession();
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
  if (authorizationStartInFlight) {
    return authorizationStartInFlight;
  }

  authorizationStartInFlight = startOryLoginOnce(nextPath, options).finally(() => {
    authorizationStartInFlight = null;
  });
  return authorizationStartInFlight;
}

async function startOryLoginOnce(nextPath: string = "/", options: StartOryLoginOptions = {}) {
  const state = randomString();
  const verifier = randomString();
  const challenge = await pkceChallenge(verifier);
  const redirectUri = oauthRedirectUri();
  const screen = options.screen ?? "login";
  const next = sanitizeAuthNext(nextPath);

  sessionStorage.setItem(STATE_KEY, state);
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  sessionStorage.setItem(NEXT_KEY, next);
  sessionStorage.setItem(
    `${TX_PREFIX}${state}`,
    JSON.stringify({ verifier, next, createdAt: Date.now() } satisfies OAuthTransaction),
  );
  pruneOAuthTransactions();

  const params = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: "code",
    scope: SCOPES,
    redirect_uri: redirectUri,
    state,
    code_challenge: challenge.value,
    code_challenge_method: challenge.method,
    screen,
  });

  const authorizationUrl = `${HYDRA_PUBLIC_URL}/oauth2/auth?${params.toString()}`;
  window.location.assign(authorizationUrl);
  return authorizationUrl;
}

export async function completeOryCallback(search: string) {
  const params = new URLSearchParams(search);
  const error = params.get("error");
  const errorDescription = params.get("error_description");
  if (error) {
    throw new Error(`${error}: ${errorDescription || "Ory authorization failed"}`);
  }

  const code = params.get("code");
  const state = params.get("state");
  const expectedState = sessionStorage.getItem(STATE_KEY);
  const transaction = readOAuthTransaction(state);
  const verifier = transaction?.verifier ?? sessionStorage.getItem(VERIFIER_KEY);
  if (!code) {
    throw new Error("OAuth callback is missing code");
  }
  if (!state || (!transaction && (!expectedState || state !== expectedState))) {
    throw new Error("OAuth state mismatch; please start login again");
  }
  if (!verifier) {
    throw new Error("OAuth code verifier is missing; please start login again");
  }

  const token = await exchangeCode(code, verifier);
  storeToken(token);
  removeOAuthTransaction(state);
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  const nextPath = transaction?.next ?? sessionStorage.getItem(NEXT_KEY) ?? "/";
  sessionStorage.removeItem(NEXT_KEY);
  window.dispatchEvent(new Event("auth:changed"));
  return sanitizeAuthNext(nextPath);
}

export async function refreshOryAccessToken() {
  if (refreshInFlight) {
    return refreshInFlight;
  }

  refreshInFlight = refreshOryAccessTokenOnce().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

async function refreshOryAccessTokenOnce() {
  const refreshToken = localStorage.getItem("refreshToken");
  if (!refreshToken) {
    return null;
  }

  const body = new URLSearchParams({
    grant_type: "refresh_token",
    refresh_token: refreshToken,
    client_id: CLIENT_ID,
  });

  const response = await fetch(`${HYDRA_PUBLIC_URL}/oauth2/token`, {
    method: "POST",
    headers: {
      accept: "application/json",
      "content-type": "application/x-www-form-urlencoded",
    },
    body,
  });

  if (!response.ok) {
    clearOrySession();
    return null;
  }

  try {
    const token = await response.json() as TokenResponse;
    storeToken(token);
    return token.access_token ?? null;
  } catch {
    clearOrySession();
    return null;
  }
}

function storeToken(token: TokenResponse) {
  if (!token.access_token) {
    throw new Error("Token response did not include access_token");
  }
  localStorage.setItem("token", token.access_token);
  if (token.refresh_token) {
    localStorage.setItem("refreshToken", token.refresh_token);
  }
}

async function exchangeCode(code: string, verifier: string) {
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    code,
    redirect_uri: oauthRedirectUri(),
    code_verifier: verifier,
    client_id: CLIENT_ID,
  });

  const response = await fetch(`${HYDRA_PUBLIC_URL}/oauth2/token`, {
    method: "POST",
    headers: {
      accept: "application/json",
      "content-type": "application/x-www-form-urlencoded",
    },
    body,
  });

  if (!response.ok) {
    throw new Error(`Hydra token exchange failed: ${response.status} ${await response.text()}`);
  }

  return response.json() as Promise<TokenResponse>;
}

async function revokeOryToken(token: string, tokenTypeHint: "access_token" | "refresh_token") {
  const body = new URLSearchParams({
    token,
    token_type_hint: tokenTypeHint,
    client_id: CLIENT_ID,
  });

  const response = await fetch(`${HYDRA_PUBLIC_URL}/oauth2/revoke`, {
    method: "POST",
    headers: {
      accept: "application/json",
      "content-type": "application/x-www-form-urlencoded",
    },
    body,
  });

  if (!response.ok) {
    throw new Error(`Hydra token revoke failed: ${response.status} ${await response.text()}`);
  }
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

function readOAuthTransaction(state: string | null): OAuthTransaction | null {
  if (!state) {
    return null;
  }
  try {
    const raw = sessionStorage.getItem(`${TX_PREFIX}${state}`);
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<OAuthTransaction>;
    if (typeof parsed.verifier !== "string" || typeof parsed.next !== "string") {
      return null;
    }
    return {
      verifier: parsed.verifier,
      next: sanitizeAuthNext(parsed.next),
      createdAt: typeof parsed.createdAt === "number" ? parsed.createdAt : Date.now(),
    };
  } catch {
    return null;
  }
}

function removeOAuthTransaction(state: string | null) {
  if (state) {
    sessionStorage.removeItem(`${TX_PREFIX}${state}`);
  }
}

function pruneOAuthTransactions() {
  const expiresAt = Date.now() - 30 * 60 * 1000;
  for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
    const key = sessionStorage.key(index);
    if (!key?.startsWith(TX_PREFIX)) {
      continue;
    }
    try {
      const value = JSON.parse(sessionStorage.getItem(key) || "{}") as Partial<OAuthTransaction>;
      if (typeof value.createdAt !== "number" || value.createdAt < expiresAt) {
        sessionStorage.removeItem(key);
      }
    } catch {
      sessionStorage.removeItem(key);
    }
  }
}

function clearOAuthTransactions() {
  for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
    const key = sessionStorage.key(index);
    if (key?.startsWith(TX_PREFIX)) {
      sessionStorage.removeItem(key);
    }
  }
}

function randomString() {
  const values = new Uint8Array(32);
  crypto.getRandomValues(values);
  return base64Url(values);
}

async function pkceChallenge(verifier: string): Promise<PkceChallenge> {
  const data = new TextEncoder().encode(verifier);
  const digest = crypto.subtle
    ? await crypto.subtle.digest("SHA-256", data)
    : sha256(data);
  return { method: "S256", value: base64Url(new Uint8Array(digest)) };
}

function sha256(input: Uint8Array) {
  const constants = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);
  const hash = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  ]);
  const lengthBits = input.length * 8;
  const paddedLength = ((input.length + 9 + 63) >> 6) << 6;
  const padded = new Uint8Array(paddedLength);
  padded.set(input);
  padded[input.length] = 0x80;
  const view = new DataView(padded.buffer);
  view.setUint32(paddedLength - 8, Math.floor(lengthBits / 0x100000000));
  view.setUint32(paddedLength - 4, lengthBits >>> 0);

  const words = new Uint32Array(64);
  for (let offset = 0; offset < paddedLength; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      words[i] = view.getUint32(offset + i * 4);
    }
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotateRight(words[i - 15], 7) ^ rotateRight(words[i - 15], 18) ^ (words[i - 15] >>> 3);
      const s1 = rotateRight(words[i - 2], 17) ^ rotateRight(words[i - 2], 19) ^ (words[i - 2] >>> 10);
      words[i] = (words[i - 16] + s0 + words[i - 7] + s1) >>> 0;
    }

    let a = hash[0];
    let b = hash[1];
    let c = hash[2];
    let d = hash[3];
    let e = hash[4];
    let f = hash[5];
    let g = hash[6];
    let h = hash[7];

    for (let i = 0; i < 64; i += 1) {
      const s1 = rotateRight(e, 6) ^ rotateRight(e, 11) ^ rotateRight(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + s1 + ch + constants[i] + words[i]) >>> 0;
      const s0 = rotateRight(a, 2) ^ rotateRight(a, 13) ^ rotateRight(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (s0 + maj) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }

    hash[0] = (hash[0] + a) >>> 0;
    hash[1] = (hash[1] + b) >>> 0;
    hash[2] = (hash[2] + c) >>> 0;
    hash[3] = (hash[3] + d) >>> 0;
    hash[4] = (hash[4] + e) >>> 0;
    hash[5] = (hash[5] + f) >>> 0;
    hash[6] = (hash[6] + g) >>> 0;
    hash[7] = (hash[7] + h) >>> 0;
  }

  const output = new Uint8Array(32);
  const outputView = new DataView(output.buffer);
  hash.forEach((word, index) => outputView.setUint32(index * 4, word));
  return output;
}

function rotateRight(value: number, bits: number) {
  return (value >>> bits) | (value << (32 - bits));
}

function base64Url(bytes: Uint8Array) {
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
