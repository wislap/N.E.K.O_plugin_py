type BrowserLocationLike = {
  origin: string;
  pathname: string;
  search?: string;
  hash?: string;
  replace(url: string): void;
};

export function cleanOAuthCallbackUrl(location: Pick<BrowserLocationLike, "origin">) {
  return `${location.origin}/#/oauth/callback`;
}

export function normalizeInitialHashRoute(location: BrowserLocationLike) {
  const search = location.search ?? "";

  if (location.pathname === "/" || location.hash) {
    return false;
  }

  if (location.pathname === "/oauth/callback") {
    location.replace(`${location.origin}/#/oauth/callback${search}`);
    return true;
  }

  location.replace(`${location.origin}/#${location.pathname}${search}`);
  return true;
}
