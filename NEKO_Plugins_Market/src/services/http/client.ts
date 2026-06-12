import { logError } from "@/lib/error-reporting";
import { refreshOryAccessToken } from "@/services/oauth";
import type { RequestBody } from "@/services/types";
import { ApiError, parseErrorResponse } from "./errors";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";
const REQUEST_ID_HEADER = "X-Request-ID";
const REQUEST_MONITOR_WINDOW_MS = 10_000;
const REQUEST_MONITOR_WARN_COUNT = 12;

const requestMonitor = new Map<string, number[]>();

function getToken() {
  return localStorage.getItem("token");
}

function createRequestId() {
  return `web-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function recordRequest(path: string) {
  if (!import.meta.env.DEV) {
    return;
  }

  const now = Date.now();
  const recent = (requestMonitor.get(path) ?? []).filter((time) => now - time < REQUEST_MONITOR_WINDOW_MS);
  recent.push(now);
  requestMonitor.set(path, recent);

  if (recent.length === REQUEST_MONITOR_WARN_COUNT) {
    console.warn(`[api-monitor] ${path} requested ${recent.length} times in ${REQUEST_MONITOR_WINDOW_MS / 1000}s`);
  }
}

function clearSession() {
  localStorage.removeItem("token");
  localStorage.removeItem("refreshToken");
  localStorage.removeItem("currentUser");
  window.dispatchEvent(new Event("auth:changed"));
}

async function refreshAccessToken() {
  try {
    const token = await refreshOryAccessToken();
    if (!token) {
      clearSession();
      return null;
    }
    window.dispatchEvent(new Event("auth:changed"));
    return token;
  } catch {
    clearSession();
    return null;
  }
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  recordRequest(path);
  const token = getToken();
  const headers = new Headers(options.headers);
  const method = options.method ?? "GET";
  const requestId = headers.get(REQUEST_ID_HEADER) ?? createRequestId();
  headers.set(REQUEST_ID_HEADER, requestId);

  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }

  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...options,
      headers
    });
  } catch (error) {
    const networkError = new ApiError(
      error instanceof Error ? error.message : "网络请求失败，请检查后端服务是否已启动。",
      {
        status: 0,
        path,
        method,
        requestId,
        detail: error
      }
    );
    logError(networkError, {
      severity: "error",
      title: "网络请求失败",
      context: { method, path, apiBaseUrl: API_BASE_URL, requestId }
    });
    throw networkError;
  }

  const responseRequestId = response.headers.get(REQUEST_ID_HEADER) ?? requestId;

  if (response.status === 401 && token) {
    const newToken = await refreshAccessToken();
    if (newToken) {
      const retryHeaders = new Headers(headers);
      retryHeaders.set("Authorization", `Bearer ${newToken}`);
      response = await fetch(`${API_BASE_URL}${path}`, {
        ...options,
        headers: retryHeaders
      });
    }
  }

  if (!response.ok) {
    const { message, responseBody, detail } = await parseErrorResponse(response);
    const error = new ApiError(message, {
      status: response.status,
      path,
      method,
      requestId: responseRequestId,
      detail,
      responseBody
    });
    logError(error, {
      severity: response.status >= 500 ? "error" : "warn",
      title: "API 请求失败",
      context: {
        method,
        path,
        status: response.status,
        requestId: responseRequestId,
        responseBody
      }
    });
    throw error;
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

export function post<T>(path: string, body?: RequestBody) {
  return request<T>(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body)
  });
}

export function put<T>(path: string, body: RequestBody) {
  return request<T>(path, {
    method: "PUT",
    body: JSON.stringify(body)
  });
}

export function del<T>(path: string) {
  return request<T>(path, { method: "DELETE" });
}

export function delWithBody<T>(path: string, body: RequestBody) {
  return request<T>(path, {
    method: "DELETE",
    body: JSON.stringify(body)
  });
}
