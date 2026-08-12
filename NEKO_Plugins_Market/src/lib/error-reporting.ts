import { toast } from "sonner";
import { copy } from "@/i18n";

export type ErrorSeverity = "debug" | "info" | "warn" | "error" | "fatal";

export interface ErrorReportOptions {
  severity?: ErrorSeverity;
  title?: string;
  userMessage?: string;
  context?: Record<string, unknown>;
  toast?: boolean;
}

export interface NormalizedError {
  id: string;
  name: string;
  message: string;
  stack?: string;
  status?: number;
  method?: string;
  path?: string;
  requestId?: string;
  detail?: unknown;
}

export interface SuccessNotifyOptions {
  description?: string;
  context?: Record<string, unknown>;
}

let globalHandlersInstalled = false;
const staleAssetReloadKey = "nekoStaleAssetReloadedAt";
const staleAssetMessagePatterns = [
  /failed to fetch dynamically imported module/i,
  /error loading dynamically imported module/i,
  /importing a module script failed/i,
  /loading chunk .+ failed/i,
  /unable to preload css/i,
  /module script load request failed/i
];

function createErrorId() {
  return `NEKO-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`.toUpperCase();
}

export function normalizeError(error: unknown): NormalizedError {
  const record = typeof error === "object" && error !== null ? error as Record<string, unknown> : {};
  const message = error instanceof Error
    ? error.message
    : typeof error === "string"
      ? error
      : copy("common:errors.unknown");

  return {
    id: createErrorId(),
    name: error instanceof Error ? error.name : "UnknownError",
    message,
    stack: error instanceof Error ? error.stack : undefined,
    status: typeof record.status === "number" ? record.status : undefined,
    method: typeof record.method === "string" ? record.method : undefined,
    path: typeof record.path === "string" ? record.path : undefined,
    requestId: typeof record.requestId === "string"
      ? record.requestId
      : typeof record.request_id === "string"
        ? record.request_id
        : undefined,
    detail: record.detail
  };
}

export function getErrorMessage(error: unknown, fallback = copy("common:errors.operationRetry")) {
  const normalized = normalizeError(error);
  return normalized.message || fallback;
}

export function logError(error: unknown, options: ErrorReportOptions = {}) {
  const severity = options.severity ?? "error";
  const normalized = normalizeError(error);
  const title = options.title ?? copy("common:errors.frontend");
  const method = normalized.method ? `${normalized.method} ` : "";
  const path = normalized.path ?? "";
  const status = normalized.status ? ` [${normalized.status}]` : "";
  const requestId = normalized.requestId ? ` request_id=${normalized.requestId}` : "";
  const header = `[${severity.toUpperCase()}] ${title} ${method}${path}${status} #${normalized.id}${requestId}`;
  const payload = {
    error: normalized,
    context: options.context ?? {},
    timestamp: new Date().toISOString(),
    location: typeof window !== "undefined" ? window.location.href : undefined
  };

  const printer = severity === "fatal" || severity === "error"
    ? console.error
    : severity === "warn"
      ? console.warn
      : console.info;

  if (console.groupCollapsed) {
    console.groupCollapsed(header);
    printer(payload);
    if (normalized.stack) {
      console.debug(normalized.stack);
    }
    console.groupEnd();
  } else {
    printer(header, payload);
  }

  return normalized;
}

export function reportError(error: unknown, options: ErrorReportOptions = {}) {
  const normalized = logError(error, options);
  if (options.toast !== false) {
    const title = options.title ?? copy("common:errors.operationFailed");
    const description = options.userMessage ?? normalized.message;
    const requestIdText = normalized.requestId
      ? copy("common:errors.requestNumber", { requestId: normalized.requestId })
      : "";
    toast.error(title, {
      description: copy("common:errors.errorNumber", {
        description,
        errorId: normalized.id,
        requestIdText,
      })
    });
  }
  return normalized;
}

export function isStaleAssetError(error: unknown) {
  const record = typeof error === "object" && error !== null ? error as Record<string, unknown> : {};
  const values = [
    error instanceof Error ? error.message : undefined,
    error instanceof Error ? error.stack : undefined,
    typeof error === "string" ? error : undefined,
    typeof record.message === "string" ? record.message : undefined,
    typeof record.reason === "string" ? record.reason : undefined,
    typeof record.src === "string" ? record.src : undefined,
    typeof record.href === "string" ? record.href : undefined
  ].filter(Boolean).join("\n");

  return staleAssetMessagePatterns.some((pattern) => pattern.test(values));
}

export function reloadForStaleAssets(reason: string) {
  if (typeof window === "undefined") {
    return false;
  }

  const lastReloadedAt = Number(sessionStorage.getItem(staleAssetReloadKey) || 0);
  if (Date.now() - lastReloadedAt < 15000) {
    return false;
  }

  sessionStorage.setItem(staleAssetReloadKey, String(Date.now()));
  console.info(copy("common:errors.staleAssetsReloading"), {
    reason,
    location: window.location.href
  });
  window.location.reload();
  return true;
}

export function notifySuccess(message: string, options?: string | SuccessNotifyOptions) {
  const description = typeof options === "string" ? options : options?.description;
  const context = typeof options === "string" ? {} : options?.context ?? {};
  toast.success(message, { description });
  console.info(`[SUCCESS] ${message}`, {
    description,
    context,
    timestamp: new Date().toISOString(),
    location: typeof window !== "undefined" ? window.location.href : undefined
  });
}

export function installGlobalErrorHandlers() {
  if (globalHandlersInstalled || typeof window === "undefined") {
    return;
  }
  globalHandlersInstalled = true;

  window.addEventListener("error", (event) => {
    if (isStaleAssetError(event.error ?? event.message)) {
      event.preventDefault();
      reloadForStaleAssets("window.error");
      return;
    }

    reportError(event.error ?? event.message, {
      severity: "fatal",
      title: copy("common:errors.pageRuntimeTitle"),
      userMessage: copy("common:errors.pageRuntimeMessage"),
      context: {
        filename: event.filename,
        lineno: event.lineno,
        colno: event.colno
      }
    });
  });

  window.addEventListener("unhandledrejection", (event) => {
    if (isStaleAssetError(event.reason)) {
      event.preventDefault();
      reloadForStaleAssets("unhandledrejection");
      return;
    }

    reportError(event.reason, {
      severity: "fatal",
      title: copy("common:errors.unhandledAsyncTitle"),
      userMessage: copy("common:errors.unhandledAsyncMessage")
    });
  });
}
