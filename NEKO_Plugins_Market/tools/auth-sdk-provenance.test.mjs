import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import { verifyAuthSdkProvenance } from "./auth-sdk-provenance.mjs";

const packageName = "@neko/auth-client";
const version = "0.1.0-rc.2";
const tarball = "neko-auth-client-0.1.0-rc.2.tgz";
const dependency = `file:.local-packages/${tarball}`;

async function createFrontendFixture() {
  const frontendRoot = await mkdtemp(path.join(tmpdir(), "neko-auth-provenance-"));
  const artifact = Buffer.from("deterministic-sdk-artifact");
  const sha256 = createHash("sha256").update(artifact).digest("hex");
  await mkdir(path.join(frontendRoot, ".local-packages"));
  await writeFile(path.join(frontendRoot, ".local-packages", tarball), artifact);
  await writeFile(
    path.join(frontendRoot, ".local-packages", "neko-auth-client.lock.json"),
    `${JSON.stringify({
      repository: "Project-N-E-K-O/neko-auth-client",
      commit: "0123456789abcdef0123456789abcdef01234567",
      package: packageName,
      version,
      tarball,
      sha256,
      contractVersion: "browser-auth-v1",
      node: "22",
      npm: "11.18.0",
    }, null, 2)}\n`,
  );
  await writeFile(
    path.join(frontendRoot, "package.json"),
    `${JSON.stringify({
      packageManager: "npm@11.18.0",
      dependencies: { [packageName]: dependency },
    }, null, 2)}\n`,
  );
  await writeFile(
    path.join(frontendRoot, "package-lock.json"),
    `${JSON.stringify({ packages: { "": { dependencies: { [packageName]: dependency } } } }, null, 2)}\n`,
  );
  return { frontendRoot, sha256 };
}

describe("Auth SDK provenance verification", () => {
  it("accepts one immutable artifact referenced by the authoritative npm lock", async () => {
    const { frontendRoot, sha256 } = await createFrontendFixture();

    const result = await verifyAuthSdkProvenance({ frontendRoot });

    assert.deepEqual(result, {
      commit: "0123456789abcdef0123456789abcdef01234567",
      contractVersion: "browser-auth-v1",
      package: packageName,
      sha256,
      tarball,
      version,
    });
  });

  it("rejects a tarball whose bytes no longer match the committed checksum", async () => {
    const { frontendRoot } = await createFrontendFixture();
    await writeFile(path.join(frontendRoot, ".local-packages", tarball), "tampered");

    await assert.rejects(
      () => verifyAuthSdkProvenance({ frontendRoot }),
      /tarball SHA-256 mismatch/,
    );
  });
});
