import { ApiError } from "./http/errors.js";

const ACCESS_TOKEN_KEY = "token";
const REFRESH_TOKEN_KEY = "refreshToken";
const CURRENT_USER_KEY = "currentUser";

export function getStoredAccessToken() {
  return localStorage.getItem(ACCESS_TOKEN_KEY);
}

export function getStoredRefreshToken() {
  return localStorage.getItem(REFRESH_TOKEN_KEY);
}

export function getStoredCurrentUser() {
  return localStorage.getItem(CURRENT_USER_KEY);
}

export function storeAccessToken(token: string) {
  localStorage.setItem(ACCESS_TOKEN_KEY, token);
}

export function storeRefreshToken(token: string) {
  localStorage.setItem(REFRESH_TOKEN_KEY, token);
}

export function storeCurrentUser(user: unknown) {
  localStorage.setItem(CURRENT_USER_KEY, JSON.stringify(user));
}

export function clearStoredCurrentUser() {
  localStorage.removeItem(CURRENT_USER_KEY);
}

export function clearMarketSession(options: { notify?: boolean } = {}) {
  localStorage.removeItem(ACCESS_TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
  clearStoredCurrentUser();

  if (options.notify ?? true) {
    broadcastAuthChanged();
  }
}

export function broadcastAuthChanged() {
  window.dispatchEvent(new Event("auth:changed"));
}

export function shouldClearStoredCredentials(error: unknown) {
  return error instanceof ApiError && error.status === 401;
}
