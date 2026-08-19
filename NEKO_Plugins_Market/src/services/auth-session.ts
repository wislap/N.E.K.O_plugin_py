import { ApiError } from "./http/errors.js";

const ACCESS_TOKEN_KEY = "token";
const REFRESH_TOKEN_KEY = "refreshToken";
const CURRENT_USER_KEY = "currentUser";
const SESSION_SOURCE_KEY = "oryAuthSessionSource";
const ORY_SESSION_SOURCE = "ory-hydra-pkce";

export function getStoredAccessToken() {
  if (!hasOrySessionSource()) {
    clearStoredCredentialsWithoutNotify();
    return null;
  }
  return localStorage.getItem(ACCESS_TOKEN_KEY);
}

export function getStoredRefreshToken() {
  if (!hasOrySessionSource()) {
    clearStoredCredentialsWithoutNotify();
    return null;
  }
  return localStorage.getItem(REFRESH_TOKEN_KEY);
}

export function getStoredCurrentUser() {
  return localStorage.getItem(CURRENT_USER_KEY);
}

export function storeAccessToken(token: string) {
  localStorage.setItem(SESSION_SOURCE_KEY, ORY_SESSION_SOURCE);
  localStorage.setItem(ACCESS_TOKEN_KEY, token);
}

export function storeRefreshToken(token: string) {
  localStorage.setItem(SESSION_SOURCE_KEY, ORY_SESSION_SOURCE);
  localStorage.setItem(REFRESH_TOKEN_KEY, token);
}

export function clearStoredRefreshToken() {
  localStorage.removeItem(REFRESH_TOKEN_KEY);
}

export function storeCurrentUser(user: unknown) {
  localStorage.setItem(CURRENT_USER_KEY, JSON.stringify(user));
}

export function clearStoredCurrentUser() {
  localStorage.removeItem(CURRENT_USER_KEY);
}

export function broadcastCurrentUserChanged() {
  window.dispatchEvent(new Event("auth:user-changed"));
}

export function clearMarketSession(options: { notify?: boolean } = {}) {
  clearStoredCredentialsWithoutNotify();

  if (options.notify ?? true) {
    broadcastAuthChanged();
  }
}

export function broadcastAuthChanged() {
  window.dispatchEvent(new Event("auth:changed"));
}

export function shouldClearStoredCredentials(error: unknown) {
  return error instanceof ApiError && (
    error.status === 401
    || isMarketIdentityConflict(error)
  );
}

export function isMarketIdentityConflict(error: unknown) {
  return error instanceof ApiError
    && error.status === 409
    && error.path === "/auth/me";
}

export function isMarketSessionChangeStorageKey(key: string | null) {
  return key === null || key === ACCESS_TOKEN_KEY;
}

function hasOrySessionSource() {
  const token = localStorage.getItem(ACCESS_TOKEN_KEY);
  const refreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
  if (!token && !refreshToken) {
    return true;
  }
  return localStorage.getItem(SESSION_SOURCE_KEY) === ORY_SESSION_SOURCE;
}

function clearStoredCredentialsWithoutNotify() {
  localStorage.removeItem(ACCESS_TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
  localStorage.removeItem(SESSION_SOURCE_KEY);
  clearStoredCurrentUser();
}
