import assert from "node:assert/strict";
import test from "node:test";

import {
  availablePackageReleases,
  presentReleaseCandidate,
  selectDefaultReleaseCandidate,
} from "../src/lib/release-candidate-presentation.js";

const candidates = [
  {
    tag_name: "v0.3.0",
    release_url: "https://github.com/example/plugin/releases/tag/v0.3.0",
    draft: false,
    prerelease: false,
    asset_names: ["plugin.neko-plugin"],
    has_package_asset: true,
    publication_state: "published" as const,
    existing_version_id: 3,
    yanked_reason: null,
  },
  {
    tag_name: "v0.2.0",
    release_url: "https://github.com/example/plugin/releases/tag/v0.2.0",
    draft: false,
    prerelease: false,
    asset_names: ["plugin.neko-plugin"],
    has_package_asset: true,
    publication_state: "yanked" as const,
    existing_version_id: 2,
    yanked_reason: "包文件打包不正确",
  },
  {
    tag_name: "v0.4.0",
    release_url: "https://github.com/example/plugin/releases/tag/v0.4.0",
    draft: false,
    prerelease: false,
    asset_names: ["plugin.neko-plugin"],
    has_package_asset: true,
    publication_state: "available" as const,
    existing_version_id: null,
    yanked_reason: null,
  },
];

test("publish dialog selects only an available package release", () => {
  assert.deepEqual(availablePackageReleases(candidates), [candidates[2]]);
  assert.equal(selectDefaultReleaseCandidate(candidates), candidates[2]);
});

test("published and yanked releases remain visible with actionable labels", () => {
  const published = presentReleaseCandidate(candidates[0]);
  const yanked = presentReleaseCandidate(candidates[1]);

  assert.equal(published.disabled, true);
  assert.match(published.label, /v0\.3\.0.*已发布/);
  assert.match(published.guidance, /不能重复发布/);

  assert.equal(yanked.disabled, true);
  assert.match(yanked.label, /v0\.2\.0.*已撤回/);
  assert.match(yanked.guidance, /包文件打包不正确/);
  assert.match(yanked.guidance, /创建新版本号/);
});
