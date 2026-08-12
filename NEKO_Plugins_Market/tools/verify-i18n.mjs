import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const SOURCE_LOCALE = "zh-CN";
const TARGET_LOCALE = "en-US";
const INTERPOLATION_PATTERN = /{{\s*([\w.]+)\s*(?:,[^}]*)?}}/g;
const CHINESE_COPY_PATTERN = /\p{Script=Han}/u;
const ENGLISH_ENDONYM_KEYS = new Set(["common:language.zhCN"]);

async function readJson(file) {
  return JSON.parse(await readFile(file, "utf8"));
}

async function listNamespaces(localeRoot) {
  return (await readdir(localeRoot, { withFileTypes: true }))
    .filter((entry) => entry.isFile() && entry.name.endsWith(".json"))
    .map((entry) => entry.name.slice(0, -5))
    .sort();
}

function flattenCatalog(value, prefix = "", result = new Map()) {
  if (typeof value === "string") {
    if (!value.trim()) {
      throw new Error(`${prefix} must not be empty`);
    }
    result.set(prefix, value);
    return result;
  }
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${prefix || "catalog"} must be a string or nested object`);
  }
  for (const [key, child] of Object.entries(value)) {
    flattenCatalog(child, prefix ? `${prefix}.${key}` : key, result);
  }
  return result;
}

function interpolationVariables(message) {
  return [...message.matchAll(INTERPOLATION_PATTERN)]
    .map((match) => match[1])
    .sort();
}

function requireSameList(actual, expected, message) {
  if (actual.length !== expected.length || actual.some((value, index) => value !== expected[index])) {
    throw new Error(`${message}: ${JSON.stringify(actual)} !== ${JSON.stringify(expected)}`);
  }
}

export async function verifyCatalogParity(localesRoot) {
  const sourceRoot = path.join(localesRoot, SOURCE_LOCALE);
  const targetRoot = path.join(localesRoot, TARGET_LOCALE);
  const sourceNamespaces = await listNamespaces(sourceRoot);
  const targetNamespaces = await listNamespaces(targetRoot);
  requireSameList(targetNamespaces, sourceNamespaces, "translation namespaces differ");

  let keyCount = 0;
  for (const namespace of sourceNamespaces) {
    const source = flattenCatalog(await readJson(path.join(sourceRoot, `${namespace}.json`)));
    const target = flattenCatalog(await readJson(path.join(targetRoot, `${namespace}.json`)));

    for (const key of source.keys()) {
      if (!target.has(key)) {
        throw new Error(`${namespace}:${key} is missing from ${TARGET_LOCALE}`);
      }
    }
    for (const key of target.keys()) {
      if (!source.has(key)) {
        throw new Error(`${namespace}:${key} is missing from ${SOURCE_LOCALE}`);
      }
    }

    for (const [key, sourceMessage] of source) {
      const targetMessage = target.get(key);
      const qualifiedKey = `${namespace}:${key}`;
      if (CHINESE_COPY_PATTERN.test(targetMessage) && !ENGLISH_ENDONYM_KEYS.has(qualifiedKey)) {
        throw new Error(`${qualifiedKey} contains Chinese copy in ${TARGET_LOCALE}`);
      }
      requireSameList(
        interpolationVariables(targetMessage),
        interpolationVariables(sourceMessage),
        `${namespace}:${key} interpolation variables differ`,
      );
    }
    keyCount += source.size;
  }

  return { keys: keyCount, namespaces: sourceNamespaces.length };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const localesRoot = path.resolve(process.argv[2] ?? "src/i18n/locales");
  try {
    const result = await verifyCatalogParity(localesRoot);
    process.stdout.write(`translation catalogs verified: ${result.namespaces} namespaces, ${result.keys} keys\n`);
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exitCode = 1;
  }
}
