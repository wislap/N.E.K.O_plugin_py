import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { formatDate, formatNumber, formatRelativeTime } from "../src/i18n/format.js";
import { currentLocale, setLocale } from "../src/i18n/index.js";
import { normalizeLocale, resolveInitialLocale } from "../src/i18n/locale.js";

describe("Market locale policy", () => {
  it("normalizes supported browser language variants", () => {
    assert.equal(normalizeLocale("zh-TW"), "zh-CN");
    assert.equal(normalizeLocale("en-GB"), "en-US");
    assert.equal(normalizeLocale("fr-FR"), undefined);
  });

  it("prefers a stored choice, then the browser, then Simplified Chinese", () => {
    assert.equal(resolveInitialLocale({ stored: "en-US", browser: ["zh-CN"] }), "en-US");
    assert.equal(resolveInitialLocale({ stored: null, browser: ["fr-FR", "en-GB"] }), "en-US");
    assert.equal(resolveInitialLocale({ stored: null, browser: ["fr-FR"] }), "zh-CN");
  });

  it("changes language without reloading or replacing the current page", async () => {
    const storedValues = new Map<string, string>();
    let reloadCount = 0;
    const browserWindow = {
      localStorage: {
        getItem: (key: string) => storedValues.get(key) ?? null,
        setItem: (key: string, value: string) => storedValues.set(key, value),
      },
      location: {
        reload: () => {
          reloadCount += 1;
        },
      },
    };
    const browserDocument = {
      documentElement: { lang: "zh-CN" },
      title: "",
    };

    Object.defineProperty(globalThis, "window", {
      configurable: true,
      value: browserWindow,
    });
    Object.defineProperty(globalThis, "document", {
      configurable: true,
      value: browserDocument,
    });

    try {
      await setLocale("en-US");
      assert.equal(currentLocale(), "en-US");
      assert.equal(browserDocument.documentElement.lang, "en-US");
      assert.equal(storedValues.get("neko.market.locale"), "en-US");
      assert.equal(reloadCount, 0);
    } finally {
      await setLocale("zh-CN");
      Reflect.deleteProperty(globalThis, "window");
      Reflect.deleteProperty(globalThis, "document");
    }
  });
});

describe("Market locale formatting", () => {
  const now = new Date("2026-08-12T12:00:00Z");

  it("formats numbers and dates with the selected locale", () => {
    assert.equal(formatNumber(12345, "zh-CN"), "1.2万");
    assert.equal(formatNumber(12345, "en-US"), "12.3K");
    assert.equal(formatDate("2026-08-01T00:00:00Z", "en-US", { timeZone: "UTC" }), "08/01/2026");
  });

  it("formats relative time without embedding language-specific copy", () => {
    const value = new Date("2026-08-12T10:00:00Z");
    assert.equal(formatRelativeTime(value, "zh-CN", now), "2小时前");
    assert.equal(formatRelativeTime(value, "en-US", now), "2 hours ago");
  });
});
