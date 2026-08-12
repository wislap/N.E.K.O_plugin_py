import { copy } from "../i18n/index.js";
export type VersionVerificationPresentation = {
  label: string;
  description: string;
  tone: "success" | "warning" | "danger" | "neutral";
};

export function presentVersionVerification(
  status: string,
  summary?: string | null,
): VersionVerificationPresentation {
  if (status === "passed") {
    return {
      label: copy("catalog:auto.versionVerificationPresentation.githubActionsVerified"),
      description: summary || copy("catalog:auto.versionVerificationPresentation.standardGithubActionsReleaseEvidenceHasBeenVerified"),
      tone: "success",
    };
  }
  if (status === "failed") {
    return {
      label: copy("catalog:auto.versionVerificationPresentation.authenticationFailed"),
      description: summary || copy("catalog:auto.versionVerificationPresentation.publishingVerificationFailed"),
      tone: "danger",
    };
  }
  if (status === "pending") {
    return {
      label: copy("catalog:auto.versionVerificationPresentation.waitingForVerification"),
      description: summary || copy("catalog:auto.versionVerificationPresentation.releaseVerificationHasNotYetBeenCompleted"),
      tone: "neutral",
    };
  }
  return {
    label: copy("catalog:auto.versionVerificationPresentation.notAutomaticallyVerified"),
    description: summary || copy("catalog:auto.versionVerificationPresentation.thereIsNoStandardGithubActionsReleaseEvidence"),
    tone: "warning",
  };
}
