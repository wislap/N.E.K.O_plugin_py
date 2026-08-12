import { copy } from "../i18n/index.js";
import type { VersionReleaseCandidate } from "../services/types.js";

export function availablePackageReleases(
  candidates: VersionReleaseCandidate[],
): VersionReleaseCandidate[] {
  return candidates.filter(
    (candidate) =>
      candidate.has_package_asset && candidate.publication_state === "available",
  );
}

export function selectDefaultReleaseCandidate(
  candidates: VersionReleaseCandidate[],
): VersionReleaseCandidate | undefined {
  return availablePackageReleases(candidates)[0];
}

export function presentReleaseCandidate(candidate: VersionReleaseCandidate): {
  disabled: boolean;
  label: string;
  guidance: string;
} {
  const beta = candidate.prerelease ? "（beta）" : "";
  if (candidate.publication_state === "yanked") {
    const reason = candidate.yanked_reason
      ? copy("submission:auto.releaseCandidatePresentation.reasonForWithdrawalValue", { value1: candidate.yanked_reason })
      : copy("submission:auto.releaseCandidatePresentation.thisVersionHasBeenWithdrawn");
    return {
      disabled: true,
      label: copy("submission:auto.releaseCandidatePresentation.valueValueWithdrawnCannotBeResent", { value1: candidate.tag_name, value2: beta }),
      guidance: copy("submission:auto.releaseCandidatePresentation.valuePleaseFixItAndCreateANew", { value1: reason }),
    };
  }
  if (candidate.publication_state === "published") {
    return {
      disabled: true,
      label: copy("submission:auto.releaseCandidatePresentation.valueValuePublished", { value1: candidate.tag_name, value2: beta }),
      guidance: copy("submission:auto.releaseCandidatePresentation.thisReleaseHasBeenReleasedInTheMarket"),
    };
  }
  return {
    disabled: false,
    label: `${candidate.tag_name}${beta}`,
    guidance: copy("submission:auto.releaseCandidatePresentation.publishable"),
  };
}
