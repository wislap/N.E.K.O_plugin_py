import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import ts from "typescript";

const CJK_PATTERN = /\p{Script=Han}/u;
const SOURCE_EXTENSIONS = new Set([".ts", ".tsx"]);

async function listSourceFiles(root) {
  const files = [];
  async function visit(directory) {
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      const file = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        await visit(file);
      } else if (SOURCE_EXTENSIONS.has(path.extname(entry.name))) {
        files.push(file);
      }
    }
  }
  await visit(root);
  return files.sort();
}

function isChineseCatalog(file) {
  return file.split(path.sep).join("/").includes("/i18n/locales/zh-CN/");
}

function runtimeText(node) {
  if (
    ts.isStringLiteral(node)
    || ts.isNoSubstitutionTemplateLiteral(node)
    || ts.isTemplateHead(node)
    || ts.isTemplateMiddle(node)
    || ts.isTemplateTail(node)
    || ts.isJsxText(node)
  ) {
    return node.text;
  }
  return undefined;
}

export async function findHardcodedCjk(sourceRoot) {
  const violations = [];
  for (const file of await listSourceFiles(path.resolve(sourceRoot))) {
    if (isChineseCatalog(file)) continue;
    const sourceText = await readFile(file, "utf8");
    const sourceFile = ts.createSourceFile(
      file,
      sourceText,
      ts.ScriptTarget.Latest,
      true,
      file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    );
    function visit(node) {
      const text = runtimeText(node);
      if (text && CJK_PATTERN.test(text)) {
        const position = sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile));
        violations.push({
          file,
          line: position.line + 1,
          column: position.character + 1,
          text: text.trim(),
        });
      }
      ts.forEachChild(node, visit);
    }
    visit(sourceFile);
  }
  return violations;
}

export async function findModuleScopedCopyCalls(sourceRoot) {
  const violations = [];
  for (const file of await listSourceFiles(path.resolve(sourceRoot))) {
    const sourceText = await readFile(file, "utf8");
    const sourceFile = ts.createSourceFile(
      file,
      sourceText,
      ts.ScriptTarget.Latest,
      true,
      file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    );
    function visit(node, insideFunction = false) {
      const nextInsideFunction = insideFunction || ts.isFunctionLike(node);
      if (
        !insideFunction
        && ts.isCallExpression(node)
        && ts.isIdentifier(node.expression)
        && node.expression.text === "copy"
      ) {
        const position = sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile));
        violations.push({
          file,
          line: position.line + 1,
          column: position.character + 1,
        });
      }
      ts.forEachChild(node, (child) => visit(child, nextInsideFunction));
    }
    visit(sourceFile);
  }
  return violations;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const sourceRoot = path.resolve(process.argv[2] ?? "src");
  const violations = await findHardcodedCjk(sourceRoot);
  const staticCopyViolations = await findModuleScopedCopyCalls(sourceRoot);
  if (violations.length || staticCopyViolations.length) {
    for (const violation of violations) {
      process.stderr.write(
        `${path.relative(process.cwd(), violation.file)}:${violation.line}:${violation.column} ${JSON.stringify(violation.text)}\n`,
      );
    }
    for (const violation of staticCopyViolations) {
      process.stderr.write(
        `${path.relative(process.cwd(), violation.file)}:${violation.line}:${violation.column} module-scoped copy() result would become stale after a language change\n`,
      );
    }
    process.stderr.write(
      `${violations.length} hardcoded CJK runtime strings and ${staticCopyViolations.length} module-scoped copy() calls found\n`,
    );
    process.exitCode = 1;
  } else {
    process.stdout.write("no hardcoded CJK runtime strings or module-scoped copy() calls found\n");
  }
}
