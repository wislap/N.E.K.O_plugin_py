export interface RepositoryPreviewFields {
  plugin_name?: string | null;
  description?: string | null;
}

export interface RepositoryPreviewSnapshot {
  resolved_commit: string;
  submitted_ref: string;
  commit_url: string;
  short_description?: string | null;
  license_name?: string | null;
}

export interface EditableRepositoryFields {
  pluginName: string;
  description: string;
}

export function repositoryPreviewSnapshotFields(
  preview: RepositoryPreviewSnapshot,
) {
  return {
    resolved_commit: preview.resolved_commit,
    submitted_ref: preview.submitted_ref,
    commit_url: preview.commit_url,
    short_description: preview.short_description?.trim() || undefined,
    license_name: preview.license_name?.trim() || undefined,
  };
}

export function applyRepositoryPreview(
  current: EditableRepositoryFields,
  preview: RepositoryPreviewFields,
): EditableRepositoryFields {
  return {
    pluginName: current.pluginName.trim()
      ? current.pluginName
      : preview.plugin_name?.trim() || current.pluginName,
    description: current.description.trim()
      ? current.description
      : preview.description?.trim() || current.description,
  };
}

export function repositoryWorkflowPresentation(
  status: "available" | "missing" | "disabled" | "unknown",
) {
  switch (status) {
    case "available":
      return {
        tone: "success" as const,
        title: "已检测到标准 Verify CI",
        description: "审核时会读取当前 commit 的 GitHub Actions 结果作为增强证据。",
      };
    case "missing":
      return {
        tone: "neutral" as const,
        title: "未检测到标准 Verify CI",
        description: "这不影响投稿；审核流程会自动降级为人工审核。",
      };
    case "disabled":
      return {
        tone: "warning" as const,
        title: "标准 Verify CI 当前未启用",
        description: "这不影响投稿；启用前会按人工审核流程处理。",
      };
    default:
      return {
        tone: "warning" as const,
        title: "暂时无法确认 Verify CI 状态",
        description: "可以继续手动填写和投稿，审核时会再次读取。",
      };
  }
}
