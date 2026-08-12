import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import { findHardcodedCjk } from "./verify-no-hardcoded-copy.mjs";

describe("Market source copy contract", () => {
  it("reports CJK in runtime strings, templates, and JSX while ignoring comments", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "neko-copy-contract-"));
    await writeFile(path.join(root, "sample.tsx"), `
      // 中文注释不属于运行时文案
      const title = "页面标题";
      const detail = \`失败：\${reason}\`;
      export const view = <button>提交审核</button>;
    `);

    const violations = await findHardcodedCjk(root);

    assert.deepEqual(violations.map(({ text }) => text), ["页面标题", "失败：", "提交审核"]);
  });

  it("ignores the Simplified Chinese translation catalog", async () => {
    const root = await mkdtemp(path.join(tmpdir(), "neko-copy-contract-"));
    const localeRoot = path.join(root, "i18n", "locales", "zh-CN");
    await mkdir(localeRoot, { recursive: true });
    await writeFile(path.join(localeRoot, "common.ts"), `export const common = { title: "插件市场" };\n`);

    assert.deepEqual(await findHardcodedCjk(root), []);
  });
});
