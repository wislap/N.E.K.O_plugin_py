import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import { verifyCatalogParity } from "./verify-i18n.mjs";

async function writeCatalog(root, locale, namespace, catalog) {
  const localeRoot = path.join(root, locale);
  await mkdir(localeRoot, { recursive: true });
  await writeFile(path.join(localeRoot, `${namespace}.json`), `${JSON.stringify(catalog)}\n`);
}

describe("Market translation catalog contract", () => {
  it("accepts catalogs with matching namespaces, keys, shapes, and interpolation variables", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "neko-i18n-contract-"));
    await writeCatalog(root, "zh-CN", "common", {
      actions: { retry: "{{seconds}} 秒后重试" },
      navigation: { home: "首页" },
    });
    await writeCatalog(root, "en-US", "common", {
      actions: { retry: "Retry in {{seconds}} seconds" },
      navigation: { home: "Home" },
    });

    const result = await verifyCatalogParity(root);

    assert.deepEqual(result, { keys: 2, namespaces: 1 });
  });

  it("rejects a missing English key", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "neko-i18n-contract-"));
    await writeCatalog(root, "zh-CN", "common", {
      navigation: { home: "首页", plugins: "插件" },
    });
    await writeCatalog(root, "en-US", "common", {
      navigation: { home: "Home" },
    });

    await assert.rejects(() => verifyCatalogParity(root), /common:navigation\.plugins.*missing from en-US/);
  });

  it("rejects interpolation variables that differ between languages", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "neko-i18n-contract-"));
    await writeCatalog(root, "zh-CN", "common", {
      retry: "{{seconds}} 秒后重试",
    });
    await writeCatalog(root, "en-US", "common", {
      retry: "Retry in {{minutes}} minutes",
    });

    await assert.rejects(() => verifyCatalogParity(root), /common:retry.*interpolation variables differ/);
  });

  it("rejects untranslated Chinese copy in the English catalog", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "neko-i18n-contract-"));
    await writeCatalog(root, "zh-CN", "common", {
      navigation: { home: "首页" },
    });
    await writeCatalog(root, "en-US", "common", {
      navigation: { home: "首页" },
    });

    await assert.rejects(() => verifyCatalogParity(root), /common:navigation\.home.*contains Chinese copy/);
  });
});
