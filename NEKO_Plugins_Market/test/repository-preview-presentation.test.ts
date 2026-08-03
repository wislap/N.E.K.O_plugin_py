import assert from "node:assert/strict";
import test from "node:test";

import {
  applyRepositoryPreview,
  repositoryPreviewSnapshotFields,
  repositoryWorkflowPresentation,
} from "../src/lib/repository-preview-presentation.js";

test("repository preview fills only empty author fields", () => {
  assert.deepEqual(
    applyRepositoryPreview(
      { pluginName: "作者自定义名称", description: "" },
      { plugin_name: "仓库名称", description: "仓库简介" },
    ),
    { pluginName: "作者自定义名称", description: "仓库简介" },
  );
});

test("repository preview binds immutable target and metadata to the draft snapshot", () => {
  assert.deepEqual(repositoryPreviewSnapshotFields({
    resolved_commit: "a".repeat(40),
    submitted_ref: "main",
    commit_url: `https://github.com/alice/demo/commit/${"a".repeat(40)}`,
    short_description: "Short plugin summary",
    license_name: "MIT",
  }), {
    resolved_commit: "a".repeat(40),
    submitted_ref: "main",
    commit_url: `https://github.com/alice/demo/commit/${"a".repeat(40)}`,
    short_description: "Short plugin summary",
    license_name: "MIT",
  });
});

test("repository preview never replaces non-empty descriptions", () => {
  assert.deepEqual(
    applyRepositoryPreview(
      { pluginName: "", description: "作者已经写过" },
      { plugin_name: "LifeKit", description: "仓库简介" },
    ),
    { pluginName: "LifeKit", description: "作者已经写过" },
  );
});

test("missing workflow is presented as an optional manual-review fallback", () => {
  const presentation = repositoryWorkflowPresentation("missing");
  assert.match(presentation.title, /未检测到/);
  assert.match(presentation.description, /不影响投稿/);
  assert.match(presentation.description, /人工审核/);
});
