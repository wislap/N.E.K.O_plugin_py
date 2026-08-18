import type { Plugin } from "../types/index.js";

export type PluginSortOption = "default" | "downloads" | "likes" | "latest";

export interface PluginListQuery {
  search: string;
  zone: string;
  sort: PluginSortOption;
  page: number;
}

type PluginListQueryUpdate = Partial<PluginListQuery>;

export interface PluginSearchHistorySession {
  editing: boolean;
  expectedLocation: string | null;
}

interface PluginSearchNavigation {
  changed: boolean;
  replace: boolean;
  session: PluginSearchHistorySession;
}

const sortOptions = new Set<PluginSortOption>([
  "default",
  "downloads",
  "likes",
  "latest",
]);

export function parsePluginListQuery(params: URLSearchParams): PluginListQuery {
  const requestedSort = params.get("sort") as PluginSortOption | null;
  const requestedPage = Number.parseInt(params.get("page") ?? "1", 10);
  return {
    search: params.get("search")?.trim() ?? "",
    zone: params.get("zone") ?? "all",
    sort: requestedSort && sortOptions.has(requestedSort) ? requestedSort : "default",
    page: Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1,
  };
}

export function pluginRouteSearchQuery(
  pathname: string,
  search: string,
): string | null {
  if (pathname !== "/plugins") {
    return null;
  }
  return parsePluginListQuery(new URLSearchParams(search)).search;
}

export function pluginSearchSubmitTarget(
  pathname: string,
  searchQuery: string,
): string | null {
  const query = searchQuery.trim();
  if (pathname === "/plugins" || !query) {
    return null;
  }
  return `/plugins?search=${encodeURIComponent(query)}`;
}

export function clampPluginListPage(requestedPage: number, totalPages: number): number {
  return Math.min(Math.max(requestedPage, 1), Math.max(totalPages, 1));
}

export type PluginPaginationItem = number | "ellipsis";

export function getPluginPaginationItems(
  currentPage: number,
  totalPages: number,
): PluginPaginationItem[] {
  if (totalPages <= 7) {
    return Array.from({ length: Math.max(totalPages, 0) }, (_, index) => index + 1);
  }
  if (currentPage <= 4) {
    return [1, 2, 3, 4, 5, "ellipsis", totalPages];
  }
  if (currentPage >= totalPages - 3) {
    return [
      1,
      "ellipsis",
      totalPages - 4,
      totalPages - 3,
      totalPages - 2,
      totalPages - 1,
      totalPages,
    ];
  }
  return [
    1,
    "ellipsis",
    currentPage - 1,
    currentPage,
    currentPage + 1,
    "ellipsis",
    totalPages,
  ];
}

export function pluginListPageNeedsCanonicalization(
  params: URLSearchParams,
  visiblePage: number,
): boolean {
  const requestedPage = params.get("page");
  if (requestedPage === null) {
    return visiblePage !== 1;
  }
  return requestedPage !== String(visiblePage);
}

export function beginPluginSearchNavigation(
  session: PluginSearchHistorySession,
  currentLocation: string,
  targetLocation: string,
): PluginSearchNavigation {
  if (currentLocation === targetLocation) {
    return {
      changed: false,
      replace: session.editing,
      session,
    };
  }
  return {
    changed: true,
    replace: session.editing,
    session: {
      editing: true,
      expectedLocation: targetLocation,
    },
  };
}

export function observePluginSearchNavigation(
  session: PluginSearchHistorySession,
  currentLocation: string,
): PluginSearchHistorySession {
  if (session.expectedLocation === currentLocation) {
    return { ...session, expectedLocation: null };
  }
  return { editing: false, expectedLocation: null };
}

export function updatePluginListSearchParams(
  current: URLSearchParams,
  update: PluginListQueryUpdate,
): URLSearchParams {
  const next = new URLSearchParams(current);
  if (update.search !== undefined) {
    setOrDelete(next, "search", update.search.trim());
  }
  if (update.zone !== undefined) {
    setOrDelete(next, "zone", update.zone === "all" ? "" : update.zone);
  }
  if (update.sort !== undefined) {
    setOrDelete(next, "sort", update.sort === "default" ? "" : update.sort);
  }
  if (
    update.search !== undefined
    || update.zone !== undefined
    || update.sort !== undefined
  ) {
    next.delete("page");
  } else if (update.page !== undefined) {
    setOrDelete(next, "page", update.page <= 1 ? "" : String(update.page));
  }
  return next;
}

export function filterAndSortPlugins(
  plugins: Plugin[],
  query: PluginListQuery,
): Plugin[] {
  let result = [...plugins];
  if (query.zone !== "all") {
    result = result.filter((plugin) => plugin.zone === query.zone);
  }
  if (query.search) {
    const normalizedSearch = query.search.toLowerCase();
    result = result.filter(
      (plugin) =>
        plugin.name.toLowerCase().includes(normalizedSearch)
        || plugin.description.toLowerCase().includes(normalizedSearch)
        || plugin.tags.some((tag) => tag.toLowerCase().includes(normalizedSearch)),
    );
  }

  switch (query.sort) {
    case "downloads":
      return result.sort((left, right) => right.downloads - left.downloads);
    case "likes":
      return result.sort((left, right) => right.likes - left.likes);
    case "latest":
      return result.sort(
        (left, right) =>
          new Date(right.updatedAt).getTime() - new Date(left.updatedAt).getTime(),
      );
    default:
      return result.sort((left, right) => {
        if (left.isRecommended && !right.isRecommended) return -1;
        if (!left.isRecommended && right.isRecommended) return 1;
        return right.downloads - left.downloads;
      });
  }
}

function setOrDelete(params: URLSearchParams, key: string, value: string): void {
  if (value) {
    params.set(key, value);
  } else {
    params.delete(key);
  }
}
