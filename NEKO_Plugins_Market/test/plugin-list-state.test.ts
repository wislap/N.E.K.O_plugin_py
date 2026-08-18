import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  beginPluginSearchNavigation,
  clampPluginListPage,
  getPluginPaginationItems,
  filterAndSortPlugins,
  parsePluginListQuery,
  pluginRouteSearchQuery,
  pluginListPageNeedsCanonicalization,
  observePluginSearchNavigation,
  pluginSearchSubmitTarget,
  updatePluginListSearchParams,
} from "../src/lib/plugin-list-state.js";
import type { Plugin } from "../src/types/index.js";

function plugin(id: string, name: string, tags: string[] = []): Plugin {
  return {
    id,
    slug: id,
    name,
    description: `${name} description`,
    version: "1.0.0",
    author: { name: "Neko", avatar: "", github: "neko" },
    githubRepo: `https://github.com/neko/${id}`,
    zone: "tool",
    tags,
    downloads: 0,
    likes: 0,
    readme: "",
    createdAt: "2026-08-05T00:00:00Z",
    updatedAt: "2026-08-05T00:00:00Z",
  };
}

describe("plugin list URL state", () => {
  it("updates visible plugins from the current URL and resets stale pagination", () => {
    const plugins = [
      plugin("weather", "Weather Helper", ["forecast"]),
      plugin("game", "Game Lookup", ["wiki"]),
    ];
    const previous = new URLSearchParams("search=weather&page=3");
    const current = updatePluginListSearchParams(previous, { search: "game" });
    const query = parsePluginListQuery(current);

    assert.equal(current.get("page"), null);
    assert.equal(query.search, "game");
    assert.deepEqual(
      filterAndSortPlugins(plugins, query).map((item) => item.id),
      ["game"],
    );

    const restored = parsePluginListQuery(previous);
    assert.deepEqual(
      filterAndSortPlugins(plugins, restored).map((item) => item.id),
      ["weather"],
    );
  });

  it("keeps the global search field aligned with plugin history navigation", () => {
    assert.equal(pluginRouteSearchQuery("/plugins", "?search=game&page=2"), "game");
    assert.equal(pluginRouteSearchQuery("/plugins", ""), "");
    assert.equal(pluginRouteSearchQuery("/upload", "?search=draft"), null);
  });

  it("canonicalizes an out-of-range page to the visible page", () => {
    assert.equal(clampPluginListPage(999, 4), 4);
    assert.equal(clampPluginListPage(3, 0), 1);
    assert.equal(clampPluginListPage(0, 4), 1);
    assert.equal(
      pluginListPageNeedsCanonicalization(new URLSearchParams("page=-1"), 1),
      true,
    );
    assert.equal(
      pluginListPageNeedsCanonicalization(new URLSearchParams(), 1),
      false,
    );
  });

  it("keeps pagination controls bounded for very large catalogs", () => {
    assert.deepEqual(getPluginPaginationItems(1, 10_000), [1, 2, 3, 4, 5, "ellipsis", 10_000]);
    assert.deepEqual(getPluginPaginationItems(5_000, 10_000), [
      1,
      "ellipsis",
      4_999,
      5_000,
      5_001,
      "ellipsis",
      10_000,
    ]);
    assert.deepEqual(getPluginPaginationItems(10_000, 10_000), [
      1,
      "ellipsis",
      9_996,
      9_997,
      9_998,
      9_999,
      10_000,
    ]);
  });

  it("preserves the previous query as one browser-history entry", () => {
    const idle = { editing: false, expectedLocation: null };
    const noChange = beginPluginSearchNavigation(
      idle,
      "/plugins?search=old",
      "/plugins?search=old",
    );
    assert.equal(noChange.changed, false);
    assert.equal(noChange.session.editing, false);

    const firstEdit = beginPluginSearchNavigation(
      idle,
      "/plugins?search=old",
      "/plugins?search=n",
    );
    assert.equal(firstEdit.replace, false);

    const editing = observePluginSearchNavigation(
      firstEdit.session,
      "/plugins?search=n",
    );
    const continuedEdit = beginPluginSearchNavigation(
      editing,
      "/plugins?search=n",
      "/plugins?search=new",
    );
    assert.equal(continuedEdit.replace, true);

    const afterBack = observePluginSearchNavigation(
      continuedEdit.session,
      "/plugins?search=old",
    );
    assert.equal(afterBack.editing, false);
  });

  it("does not duplicate history when the live search form is submitted", () => {
    assert.equal(pluginSearchSubmitTarget("/plugins", "new"), null);
    assert.equal(
      pluginSearchSubmitTarget("/upload", " new "),
      "/plugins?search=new",
    );
    assert.equal(pluginSearchSubmitTarget("/upload", "   "), null);
  });
});
