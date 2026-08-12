import { copy } from "../i18n/index.js";
import { post, request } from "./http/client";
import type {
  PluginVersion,
  VersionReleaseCandidate,
  VersionPublishRequest,
  VersionYankRequest,
  VersionYankResponse
} from "./types";

interface ListParams {
  channel?: "stable" | "beta";
  /** 默认 false；版本管理 UI 一般传 true 以便显示已撤回历史 */
  includeYanked?: boolean;
}

/** 错误码 → 本地化文案；与后端 `app/errors/version_errors.py` 对齐。 */
function versionErrorMessages(): Record<string, string> {
  return {
    forbidden: copy("submission:auto.versions.permissionDenied"),
    release_repo_mismatch: copy("submission:auto.versions.githubReleaseDoesNotBelongToTheRepository"),
    release_asset_not_found: copy("submission:auto.versions.theNekoPluginNekoBundleAssetWasNot"),
    release_asset_too_large: copy("submission:auto.versions.theReleaseAssetExceedsThe200MibLimit"),
    release_publish_failed: copy("submission:auto.versions.failedToPullOrProcessReleasePleaseTry"),
    version_already_exists: copy("submission:auto.versions.thisVersionNumberAlreadyExists"),
    version_already_yanked: copy("submission:auto.versions.thisVersionHasBeenWithdrawn"),
    version_yanked_cannot_republish:
      copy("submission:auto.versions.thisVersionHasBeenWithdrawnAndCannotBe"),
    latest_version_not_found: copy("submission:auto.versions.thereIsCurrentlyNoAvailableVersionOfThis"),
    invalid_channel: copy("submission:auto.versions.unsupportedChannel")
  };
}

/** 从 axios / fetch 错误对象里提取 backend 的 code → 中文文案。 */
export function getVersionErrorMessage(
  err: unknown,
  fallback = copy("submission:auto.versions.operationFailed")
): string {
  const errorMessages = versionErrorMessages();
  // 后端响应 JSON 形如 {"detail": "...", "code": "..."}
  // 客户端 ApiError 把它存放在 responseBody 中（services/http/errors.ts）
  const body = (err as { responseBody?: { detail?: string; code?: string } })?.responseBody;
  if (body?.code === "release_publish_failed" && body.detail) {
    return body.detail;
  }
  if (body?.code && errorMessages[body.code]) {
    return errorMessages[body.code];
  }
  if (body?.detail) return body.detail;
  // axios 风格 fallback（以防未来切到 axios）
  const axiosLike = (err as { response?: { data?: { detail?: string; code?: string } } })?.response
    ?.data;
  if (axiosLike?.code === "release_publish_failed" && axiosLike.detail) {
    return axiosLike.detail;
  }
  if (axiosLike?.code && errorMessages[axiosLike.code]) {
    return errorMessages[axiosLike.code];
  }
  if (axiosLike?.detail) return axiosLike.detail;
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

export const versionsApi = {
  list(pluginId: number, params: ListParams = {}) {
    const search = new URLSearchParams();
    if (params.channel) search.set("channel", params.channel);
    if (params.includeYanked !== undefined)
      search.set("include_yanked", String(params.includeYanked));
    const qs = search.toString();
    return request<PluginVersion[]>(`/plugins/${pluginId}/versions${qs ? `?${qs}` : ""}`);
  },

  listForManagement(pluginId: number, params: ListParams = {}) {
    const search = new URLSearchParams();
    if (params.channel) search.set("channel", params.channel);
    if (params.includeYanked !== undefined)
      search.set("include_yanked", String(params.includeYanked));
    const qs = search.toString();
    return request<PluginVersion[]>(
      `/plugins/${pluginId}/versions/manage${qs ? `?${qs}` : ""}`
    );
  },

  latest(pluginId: number, channel: "stable" | "beta" = "stable") {
    return request<PluginVersion>(`/plugins/${pluginId}/versions/latest?channel=${channel}`);
  },

  releaseCandidates(pluginId: number) {
    return request<VersionReleaseCandidate[]>(`/plugins/${pluginId}/versions/release-candidates`);
  },

  publishFromRelease(pluginId: number, body: VersionPublishRequest) {
    return post<PluginVersion>(
      `/plugins/${pluginId}/versions/publish-from-release`,
      body
    );
  },

  yank(pluginId: number, versionId: number, body: VersionYankRequest) {
    return post<VersionYankResponse>(
      `/plugins/${pluginId}/versions/${versionId}/yank`,
      body
    );
  }
};
