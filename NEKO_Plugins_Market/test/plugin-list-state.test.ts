import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  filterAndSortPlugins,
  parsePluginListQuery,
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
});
