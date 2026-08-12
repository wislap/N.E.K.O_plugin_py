import { copy } from "../i18n/index.js";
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
        title: copy("review:auto.repositoryPreviewPresentation.standardVerifyCiDetected"),
        description: copy("review:auto.repositoryPreviewPresentation.duringTheReviewTheGithubActionsResultsOf"),
      };
    case "missing":
      return {
        tone: "neutral" as const,
        title: copy("review:auto.repositoryPreviewPresentation.standardVerifyCiNotDetected"),
        description: copy("review:auto.repositoryPreviewPresentation.thisDoesNotAffectSubmissionsTheReviewProcess"),
      };
    case "disabled":
      return {
        tone: "warning" as const,
        title: copy("review:auto.repositoryPreviewPresentation.standardVerifyCiIsNotCurrentlyEnabled"),
        description: copy("review:auto.repositoryPreviewPresentation.thisDoesNotAffectSubmissionsTheyWillBe"),
      };
    default:
      return {
        tone: "warning" as const,
        title: copy("review:auto.repositoryPreviewPresentation.unableToConfirmVerifyCiStatusAtThe"),
        description: copy("review:auto.repositoryPreviewPresentation.youCanContinueToFillInAndSubmit"),
      };
  }
}
