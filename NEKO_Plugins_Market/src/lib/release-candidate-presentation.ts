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
      ? `撤回原因：${candidate.yanked_reason}。`
      : "该版本已撤回。";
    return {
      disabled: true,
      label: `${candidate.tag_name}${beta}（已撤回，不可重发）`,
      guidance: `${reason}请修复后在 GitHub 创建新版本号。`,
    };
  }
  if (candidate.publication_state === "published") {
    return {
      disabled: true,
      label: `${candidate.tag_name}${beta}（已发布）`,
      guidance: "该 Release 已在 Market 发布，不能重复发布。",
    };
  }
  return {
    disabled: false,
    label: `${candidate.tag_name}${beta}`,
    guidance: "可发布",
  };
}
