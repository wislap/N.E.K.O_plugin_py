import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, it } from "node:test";

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

async function readPngDimensions(relativePath) {
  const image = await readFile(path.join(frontendRoot, relativePath));
  assert.deepEqual(image.subarray(0, 8), Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  return {
    width: image.readUInt32BE(16),
    height: image.readUInt32BE(20),
  };
}

describe("Market browser icons", () => {
  it("publishes explicit square icons for browser tabs and home screens", async () => {
    const html = await readFile(path.join(frontendRoot, "index.html"), "utf8");

    assert.match(html, /<link rel="icon" type="image\/png" href="\/favicon\.png" \/>/);
    assert.match(html, /<link rel="apple-touch-icon" href="\/apple-touch-icon\.png" \/>/);
    assert.deepEqual(await readPngDimensions("public/favicon.png"), { width: 128, height: 128 });
    assert.deepEqual(await readPngDimensions("public/apple-touch-icon.png"), { width: 180, height: 180 });
  });
});
