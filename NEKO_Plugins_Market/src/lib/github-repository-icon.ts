export function isGitHubRepositoryIconUrl(
  iconUrl?: string | null,
  repositoryUrl?: string | null,
) {
  if (!iconUrl || !repositoryUrl) return false;

  try {
    const repository = new URL(repositoryUrl);
    const icon = new URL(iconUrl);
    if (
      repository.protocol !== "https:"
      || repository.hostname.toLowerCase() !== "github.com"
      || repository.username
      || repository.password
      || repository.port
      || repository.search
      || repository.hash
      || icon.protocol !== "https:"
      || icon.username
      || icon.password
      || icon.port
      || icon.search
      || icon.hash
    ) return false;

    const [repoOwner, repoName, ...repoRemainder] = repository.pathname
      .split("/")
      .filter(Boolean);
    if (!repoOwner || !repoName || repoRemainder.length) return false;

    const iconParts = icon.pathname.split("/").filter(Boolean);
    let owner: string | undefined;
    let repo: string | undefined;
    if (icon.hostname.toLowerCase() === "raw.githubusercontent.com" && iconParts.length >= 4) {
      [owner, repo] = iconParts;
    } else if (
      icon.hostname.toLowerCase() === "github.com"
      && iconParts.length >= 5
      && iconParts[2] === "raw"
    ) {
      [owner, repo] = iconParts;
    } else {
      return false;
    }

    return owner.toLowerCase() === repoOwner.toLowerCase()
      && repo.toLowerCase() === repoName.replace(/\.git$/i, "").toLowerCase();
  } catch {
    return false;
  }
}
