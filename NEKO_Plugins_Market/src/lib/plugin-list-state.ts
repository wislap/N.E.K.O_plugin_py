import type { Plugin } from "../types/index.js";

export type PluginSortOption = "default" | "downloads" | "likes" | "latest";

export interface PluginListQuery {
  search: string;
  zone: string;
  sort: PluginSortOption;
  page: number;
}

type PluginListQueryUpdate = Partial<PluginListQuery>;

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
