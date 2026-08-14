import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { presentPluginCard } from "../src/lib/plugin-card-presentation.js";
import type { Plugin } from "../src/types/index.js";

function plugin(overrides: Partial<Plugin> = {}): Plugin {
  return {
    id: "weather",
    slug: "weather",
    name: "Weather Helper",
    description: "Weather reminders",
    version: "1.2.3",
    author: { name: "Neko", avatar: "", github: "neko" },
    githubRepo: "https://github.com/neko/weather",
    zone: "function",
    tags: ["weather", "reminder", "efficiency", "tools"],
    downloads: 12,
    likes: 3,
    readme: "",
    createdAt: "2026-08-05T00:00:00Z",
    updatedAt: "2026-08-05T00:00:00Z",
    ...overrides,
  };
}

describe("plugin card presentation", () => {
  it("exposes only real version and repository destinations", () => {
    assert.deepEqual(
      presentPluginCard(plugin({ version: "", githubRepo: "  " })),
      {
        recommended: false,
        version: null,
        repositoryUrl: null,
        visibleTags: ["weather", "reminder", "efficiency"],
        hiddenTagCount: 1,
      },
    );
  });

  it("does not expose rating data while cards have no real rating product", () => {
    const presentation = presentPluginCard(plugin({
      aiRating: {
        functionality: "B",
        security: "C",
        documentation: "D",
        ratedAt: "2026-08-05T00:00:00Z",
      },
      adminRating: {
        functionality: "S",
        security: "A",
        documentation: "B",
        ratedAt: "2026-08-06T00:00:00Z",
      },
    }));

    assert.equal("rating" in presentation, false);
  });

  it("keeps an empty tag collection empty", () => {
    const presentation = presentPluginCard(plugin({ tags: [], aiRating: null, adminRating: null }));

    assert.deepEqual(presentation.visibleTags, []);
    assert.equal(presentation.hiddenTagCount, 0);
  });

  it("preserves recommendation state without surfacing an AI assessment", () => {
    const presentation = presentPluginCard(plugin({
      isRecommended: true,
      adminRating: null,
      aiRating: {
        functionality: "A",
        security: "B",
        documentation: "C",
        ratedAt: "2026-08-07T00:00:00Z",
      },
    }));

    assert.equal(presentation.recommended, true);
    assert.equal("rating" in presentation, false);
  });
});
