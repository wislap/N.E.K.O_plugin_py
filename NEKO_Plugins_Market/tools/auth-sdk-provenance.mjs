import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const LOCK_FILE = ".local-packages/neko-auth-client.lock.json";
const EXPECTED_REPOSITORY = "Project-N-E-K-O/neko-auth-client";

async function readJson(file) {
  return JSON.parse(await readFile(file, "utf8"));
}

async function sha256(file) {
  const bytes = await readFile(file);
  return createHash("sha256").update(bytes).digest("hex");
}

function requireEqual(actual, expected, label) {
  if (actual !== expected) {
    throw new Error(`${label} mismatch: expected ${expected}, got ${actual ?? "<missing>"}`);
  }
}

function requireLockShape(lock) {
  const requiredStrings = [
    "repository",
    "commit",
    "package",
    "version",
    "tarball",
    "sha256",
    "contractVersion",
    "node",
    "npm",
  ];
  for (const key of requiredStrings) {
    if (typeof lock[key] !== "string" || !lock[key].trim()) {
      throw new Error(`provenance ${key} is required`);
    }
  }
  if (!/^[0-9a-f]{40}$/.test(lock.commit)) {
    throw new Error("provenance commit must be a full 40-character Git SHA");
  }
  if (!/^[0-9a-f]{64}$/.test(lock.sha256)) {
    throw new Error("provenance sha256 must be a lowercase SHA-256 digest");
  }
}

export async function verifyAuthSdkProvenance({
  frontendRoot,
  sourceDir,
  packedTarball,
}) {
  const root = path.resolve(frontendRoot);
  const lock = await readJson(path.join(root, LOCK_FILE));
  requireLockShape(lock);
  requireEqual(lock.repository, EXPECTED_REPOSITORY, "Auth repository");

  const dependency = `file:.local-packages/${lock.tarball}`;
  const artifact = path.join(root, ".local-packages", lock.tarball);
  const artifactSha256 = await sha256(artifact);
  requireEqual(artifactSha256, lock.sha256, "tarball SHA-256");

  const packageJson = await readJson(path.join(root, "package.json"));
  requireEqual(packageJson.packageManager, `npm@${lock.npm}`, "packageManager");
  requireEqual(packageJson.dependencies?.[lock.package], dependency, "package.json dependency");

  const packageLock = await readJson(path.join(root, "package-lock.json"));
  requireEqual(
    packageLock.packages?.[""]?.dependencies?.[lock.package],
    dependency,
    "package-lock.json dependency",
  );

  if (sourceDir) {
    const sourceRoot = path.resolve(sourceDir);
    const sourceCommit = execFileSync(
      "git",
      ["-C", sourceRoot, "rev-parse", "HEAD"],
      { encoding: "utf8" },
    ).trim();
    requireEqual(sourceCommit, lock.commit, "Auth source commit");

    const sourcePackage = await readJson(
      path.join(sourceRoot, "packages", "auth-client", "package.json"),
    );
    requireEqual(sourcePackage.name, lock.package, "Auth source package name");
    requireEqual(sourcePackage.version, lock.version, "Auth source package version");
    requireEqual(sourcePackage.packageManager, `npm@${lock.npm}`, "Auth source package manager");
    requireEqual(
      sourcePackage.nekoAuthContract,
      lock.contractVersion,
      "Auth source contract version",
    );
  }

  if (packedTarball) {
    const rebuiltSha256 = await sha256(path.resolve(packedTarball));
    requireEqual(rebuiltSha256, lock.sha256, "rebuilt tarball SHA-256");
  }

  return {
    commit: lock.commit,
    contractVersion: lock.contractVersion,
    package: lock.package,
    sha256: lock.sha256,
    tarball: lock.tarball,
    version: lock.version,
  };
}

function parseArguments(args) {
  const options = { frontendRoot: process.cwd() };
  for (let index = 0; index < args.length; index += 1) {
    const name = args[index];
    const value = args[index + 1];
    if (name === "--frontend-root" && value) {
      options.frontendRoot = value;
      index += 1;
    } else if (name === "--source-dir" && value) {
      options.sourceDir = value;
      index += 1;
    } else if (name === "--packed-tarball" && value) {
      options.packedTarball = value;
      index += 1;
    } else {
      throw new Error(`unknown or incomplete argument: ${name}`);
    }
  }
  return options;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  verifyAuthSdkProvenance(parseArguments(process.argv.slice(2)))
    .then((result) => {
      process.stdout.write(`Auth SDK provenance verified: ${result.version} ${result.sha256}\n`);
    })
    .catch((error) => {
      process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
      process.exitCode = 1;
    });
}
