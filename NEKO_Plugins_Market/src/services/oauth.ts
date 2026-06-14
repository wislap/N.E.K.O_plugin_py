const viteEnv = (import.meta as { readonly env?: Record<string, string | undefined> }).env ?? {};
const HYDRA_PUBLIC_URL = (viteEnv.VITE_ORY_HYDRA_PUBLIC_URL ?? "http://127.0.0.1:4444").replace(/\/+$/, "");
const AUTH_WEB_URL = (viteEnv.VITE_ORY_AUTH_WEB_URL ?? "http://127.0.0.1:4455").replace(/\/+$/, "");
const CLIENT_ID = viteEnv.VITE_OAUTH_CLIENT_ID ?? "neko-plugin-market-web-dev";
const SCOPES = viteEnv.VITE_OAUTH_SCOPES ?? "openid email profile offline";
const STATE_KEY = "oryOAuthState";
const VERIFIER_KEY = "oryOAuthCodeVerifier";
const NEXT_KEY = "oryOAuthNext";
let refreshInFlight: Promise<string | null> | null = null;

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
  method: "S256" | "plain";
  value: string;
};

export function authAccountUrl() {
  const url = new URL(`${AUTH_WEB_URL}/account`);
  url.searchParams.set("return_to", window.location.href);
  return url.toString();
}

export function authLogoutUrl(returnTo: string = `${window.location.origin}/#/`) {
  const url = new URL(`${AUTH_WEB_URL}/logout`);
  url.searchParams.set("return_to", marketLogoutCompleteUrl(returnTo));
  return url.toString();
}

export function clearOrySession() {
  localStorage.removeItem("token");
  localStorage.removeItem("refreshToken");
  localStorage.removeItem("currentUser");
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  sessionStorage.removeItem(NEXT_KEY);
  window.dispatchEvent(new Event("auth:changed"));
}

export async function startOryLogin(nextPath: string = "/", options: StartOryLoginOptions = {}) {
  const state = randomString();
  const verifier = randomString();
  const challenge = await pkceChallenge(verifier);
  const redirectUri = oauthRedirectUri();
  const screen = options.screen ?? "login";

  sessionStorage.setItem(STATE_KEY, state);
  sessionStorage.setItem(VERIFIER_KEY, verifier);
  sessionStorage.setItem(NEXT_KEY, sanitizeNext(nextPath));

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

  window.location.assign(`${HYDRA_PUBLIC_URL}/oauth2/auth?${params.toString()}`);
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
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  if (!code) {
    throw new Error("OAuth callback is missing code");
  }
  if (!state || !expectedState || state !== expectedState) {
    throw new Error("OAuth state mismatch; please start login again");
  }
  if (!verifier) {
    throw new Error("OAuth code verifier is missing; please start login again");
  }

  const token = await exchangeCode(code, verifier);
  storeToken(token);
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);
  const nextPath = sessionStorage.getItem(NEXT_KEY) || "/";
  sessionStorage.removeItem(NEXT_KEY);
  window.dispatchEvent(new Event("auth:changed"));
  return sanitizeNext(nextPath);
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

function oauthRedirectUri() {
  return viteEnv.VITE_OAUTH_REDIRECT_URI ?? `${window.location.origin}/oauth/callback`;
}

function marketLogoutCompleteUrl(returnTo: string) {
  const url = new URL(window.location.origin);
  url.hash = `/logout/complete?return_to=${encodeURIComponent(sanitizeMarketReturnTo(returnTo))}`;
  return url.toString();
}

function sanitizeNext(nextPath: string) {
  return nextPath.startsWith("/") && !nextPath.startsWith("//") ? nextPath : "/";
}

function sanitizeMarketReturnTo(returnTo: string) {
  try {
    const url = new URL(returnTo, window.location.origin);
    return url.origin === window.location.origin ? url.toString() : `${window.location.origin}/#/`;
  } catch {
    return `${window.location.origin}/#/`;
  }
}

function randomString() {
  const values = new Uint8Array(32);
  crypto.getRandomValues(values);
  return base64Url(values);
}

async function pkceChallenge(verifier: string): Promise<PkceChallenge> {
  if (!crypto.subtle) {
    return { method: "plain", value: verifier };
  }

  const data = new TextEncoder().encode(verifier);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return { method: "S256", value: base64Url(new Uint8Array(digest)) };
}

function base64Url(bytes: Uint8Array) {
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
