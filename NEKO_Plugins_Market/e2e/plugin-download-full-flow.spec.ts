import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page } from '@playwright/test';

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const marketRoot = path.resolve(frontendRoot, '..');
const apiBaseUrl = 'http://127.0.0.1:8000/api/v1';
const approvedPluginSlug = 'demo-weather-helper';
const unpublishedPluginSlug = 'demo-disabled-translator';
const e2ePackageBytes = Buffer.from('N.E.K.O plugin E2E fixture\nversion=1.0.0\n', 'utf8');
const e2ePackageSha256 = createHash('sha256').update(e2ePackageBytes).digest('hex');

let packageServer: Server;
let e2ePackageUrl = '';
let packageRequestCount = 0;

type DatabasePlugin = {
  id: number;
  name: string;
  slug: string;
  status: string;
  downloadCount: number;
  packageUrl: string;
  packageSha256: string;
};

type PublicPlugin = {
  id: number;
  name: string;
  slug: string;
  download_count: number;
  latest_version: {
    package_url: string;
    package_sha256: string;
  } | null;
};

function databasePath() {
  const databaseUrl = process.env.DATABASE_URL ?? 'sqlite+aiosqlite:///./plugin_market.db';
  const prefix = 'sqlite+aiosqlite:///';
  if (!databaseUrl.startsWith(prefix)) {
    throw new Error(`Download E2E requires a real SQLite database, received: ${databaseUrl}`);
  }

  const rawPath = databaseUrl.slice(prefix.length).split('?', 1)[0];
  return path.isAbsolute(rawPath) ? rawPath : path.resolve(marketRoot, rawPath);
}

function readPluginFromSqlite(slug: string): DatabasePlugin {
  const script = String.raw`
import json
import sqlite3
import sys

database_path, slug = sys.argv[1:]
connection = sqlite3.connect(database_path, timeout=5)
connection.row_factory = sqlite3.Row
connection.execute("PRAGMA busy_timeout=5000")
row = connection.execute(
    """
    SELECT
        plugins.id,
        plugins.name,
        plugins.slug,
        plugins.status,
        plugins.download_count,
        versions.id AS version_id,
        versions.package_url,
        versions.package_sha256
    FROM plugins
    LEFT JOIN versions
      ON versions.plugin_id = plugins.id
     AND versions.is_latest = 1
     AND versions.channel = 'stable'
    WHERE plugins.slug = ?
    """,
    (slug,),
).fetchone()
if row is None:
    raise SystemExit(f"Seeded plugin not found: {slug}")
print(json.dumps({
    "id": row["id"],
    "name": row["name"],
    "slug": row["slug"],
    "status": row["status"],
    "downloadCount": row["download_count"],
    "packageUrl": row["package_url"] or "",
    "packageSha256": row["package_sha256"] or "",
}))
connection.close()
`;
  const output = execFileSync(
    'python3',
    ['-c', script, databasePath(), slug],
    { cwd: marketRoot, encoding: 'utf8' },
  );
  return JSON.parse(output) as DatabasePlugin;
}

function setLatestPackageFixture(slug: string, packageUrl: string, packageSha256: string) {
  const script = String.raw`
import sqlite3
import sys

database_path, slug, package_url, package_sha256 = sys.argv[1:]
connection = sqlite3.connect(database_path, timeout=5)
connection.execute("PRAGMA busy_timeout=5000")
cursor = connection.execute(
    """
    UPDATE versions
       SET package_url = ?, package_sha256 = ?
     WHERE plugin_id = (SELECT id FROM plugins WHERE slug = ?)
       AND is_latest = 1
       AND channel = 'stable'
    """,
    (package_url, package_sha256, slug),
)
if cursor.rowcount != 1:
    raise SystemExit(f"Expected one latest stable version for {slug}, updated {cursor.rowcount}")
connection.commit()
connection.close()
`;
  execFileSync(
    'python3',
    ['-c', script, databasePath(), slug, packageUrl, packageSha256],
    { cwd: marketRoot, stdio: 'inherit' },
  );
}

function formatDetailDownloadCount(count: number) {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`;
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}K`;
  return String(count);
}

test.beforeAll(async () => {
  packageServer = createServer((request, response) => {
    if (request.url !== '/demo-weather-helper.neko-plugin') {
      response.writeHead(404).end();
      return;
    }
    packageRequestCount += 1;
    response.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Length': String(e2ePackageBytes.length),
    });
    response.end(e2ePackageBytes);
  });
  await new Promise<void>((resolve, reject) => {
    packageServer.once('error', reject);
    packageServer.listen(0, '127.0.0.1', resolve);
  });
  const address = packageServer.address() as AddressInfo;
  e2ePackageUrl = `http://127.0.0.1:${address.port}/demo-weather-helper.neko-plugin`;
  setLatestPackageFixture(approvedPluginSlug, e2ePackageUrl, e2ePackageSha256);

  const seeded = readPluginFromSqlite(approvedPluginSlug);
  expect(seeded.status.toLowerCase()).toBe('approved');
  expect(seeded.packageUrl).toBe(e2ePackageUrl);
  expect(seeded.packageSha256).toBe(e2ePackageSha256);
});

test.afterAll(async () => {
  await new Promise<void>((resolve, reject) => {
    packageServer.close((error) => error ? reject(error) : resolve());
  });
});

test('approved plugin downloads through the public market and persists its count', async ({ page, request }) => {
  const before = readPluginFromSqlite(approvedPluginSlug);
  const detailBefore = await request.get(`${apiBaseUrl}/plugins/${before.id}`);
  expect(detailBefore.status()).toBe(200);
  const publicPluginBefore = await detailBefore.json() as PublicPlugin;
  expect(publicPluginBefore.slug).toBe(approvedPluginSlug);
  expect(publicPluginBefore.download_count).toBe(before.downloadCount);
  expect(publicPluginBefore.latest_version?.package_sha256).toBe(e2ePackageSha256);

  await page.goto('/#/plugins');
  await expect(page.getByRole('heading', { name: '所有插件' })).toBeVisible();
  const pluginCard = page.locator('article[role="link"]').filter({ hasText: before.name });
  await expect(pluginCard).toHaveCount(1);
  await pluginCard.click();

  await expect(page).toHaveURL(new RegExp(`#/plugin/${before.id}$`));
  await expect(page.getByRole('heading', { name: before.name }).first()).toBeVisible();
  const downloadStat = page.getByText('次下载', { exact: true }).locator('..');
  await expect(downloadStat.getByText(formatDetailDownloadCount(before.downloadCount), { exact: true })).toBeVisible();

  const recordResponsePromise = page.waitForResponse((response) => (
    new URL(response.url()).pathname === `/api/v1/plugins/${before.id}/download`
      && response.request().method() === 'POST'
  ));
  const packageRequestsBeforeClick = packageRequestCount;
  const packagePopupPromise = page.waitForEvent('popup');
  const downloadButton = page.getByRole('button', { name: /^(安装插件|安装到 N\.E\.K\.O)$/ });
  await expect(downloadButton).toBeEnabled();
  await downloadButton.click();

  const recordResponse = await recordResponsePromise;
  expect(recordResponse.status()).toBe(200);
  await expect(recordResponse.json()).resolves.toMatchObject({ message: '下载记录已更新' });
  await packagePopupPromise;
  await expect.poll(
    () => packageRequestCount,
    { message: 'The browser download action should reach the real package server' },
  ).toBe(packageRequestsBeforeClick + 1);

  const packageResponse = await request.get(before.packageUrl);
  expect(packageResponse.status()).toBe(200);
  const downloadedPackage = await packageResponse.body();
  expect(downloadedPackage.equals(e2ePackageBytes)).toBe(true);
  expect(createHash('sha256').update(downloadedPackage).digest('hex')).toBe(before.packageSha256);

  const expectedCount = before.downloadCount + 1;
  await expect(downloadStat.getByText(formatDetailDownloadCount(expectedCount), { exact: true })).toBeVisible();

  await expect.poll(
    () => readPluginFromSqlite(approvedPluginSlug).downloadCount,
    { message: 'The real SQLite download_count should be incremented exactly once' },
  ).toBe(expectedCount);

  const detailAfter = await request.get(`${apiBaseUrl}/plugins/${before.id}`);
  expect(detailAfter.status()).toBe(200);
  expect(((await detailAfter.json()) as PublicPlugin).download_count).toBe(expectedCount);

  await page.reload();
  await expect(page.getByRole('heading', { name: before.name }).first()).toBeVisible();
  await expect(
    page.getByText('次下载', { exact: true }).locator('..')
      .getByText(formatDetailDownloadCount(expectedCount), { exact: true }),
  ).toBeVisible();
});

test('failed download recording has no package side effects and a retry succeeds once', async ({ context, page, request }) => {
  const before = readPluginFromSqlite(approvedPluginSlug);
  const packageRequestsBeforeFailure = packageRequestCount;
  const packagePopups: Page[] = [];
  let recordAttempts = 0;
  let releaseFirstResponse = () => {};
  const firstResponseGate = new Promise<void>((resolve) => {
    releaseFirstResponse = resolve;
  });

  page.on('popup', (popup) => packagePopups.push(popup));
  await page.route(`**/api/v1/plugins/${before.id}/download`, async (route) => {
    if (route.request().method() !== 'POST') {
      await route.continue();
      return;
    }
    recordAttempts += 1;
    if (recordAttempts === 1) {
      await firstResponseGate;
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'controlled download recording failure' }),
      });
      return;
    }
    await route.continue();
  });

  await page.goto(`/#/plugin/${before.id}`);
  await expect(page.getByRole('heading', { name: before.name }).first()).toBeVisible();
  const downloadStat = page.getByText('次下载', { exact: true }).locator('..');
  const downloadButton = page.getByRole('button', {
    name: /^(安装插件|安装到 N\.E\.K\.O|正在记录\.\.\.)$/,
  });
  await expect(downloadButton).toBeEnabled();

  const failedResponsePromise = page.waitForResponse((response) => (
    new URL(response.url()).pathname === `/api/v1/plugins/${before.id}/download`
      && response.request().method() === 'POST'
  ));
  await downloadButton.click();
  await expect(downloadButton).toBeDisabled();
  releaseFirstResponse();

  const failedResponse = await failedResponsePromise;
  expect(failedResponse.status()).toBe(503);
  await expect(downloadButton).toBeEnabled();
  await page.waitForTimeout(500);

  const packagePopupsAfterFailure = packagePopups.length;
  const packageRequestsAfterFailure = packageRequestCount;
  expect(
    readPluginFromSqlite(approvedPluginSlug).downloadCount,
    'A failed record request must not increment the real SQLite count',
  ).toBe(before.downloadCount);
  await expect(
    downloadStat.getByText(formatDetailDownloadCount(before.downloadCount), { exact: true }),
  ).toBeVisible();

  const retryResponsePromise = page.waitForResponse((response) => (
    new URL(response.url()).pathname === `/api/v1/plugins/${before.id}/download`
      && response.request().method() === 'POST'
  ));
  const retryPackageRequestPromise = context.waitForEvent('request', (browserRequest) => (
    browserRequest.url() === e2ePackageUrl
  ));
  const retryPopupPromise = page.waitForEvent('popup');
  await downloadButton.click();

  const retryResponse = await retryResponsePromise;
  expect(retryResponse.status()).toBe(200);
  await expect(retryResponse.json()).resolves.toMatchObject({ message: '下载记录已更新' });
  const retryPopup = await retryPopupPromise;
  const retryPackageRequest = await retryPackageRequestPromise;
  expect(retryPackageRequest.url()).toBe(e2ePackageUrl);
  expect(retryPackageRequest.frame().page()).toBe(retryPopup);

  const expectedCount = before.downloadCount + 1;
  await expect(downloadStat.getByText(formatDetailDownloadCount(expectedCount), { exact: true })).toBeVisible();
  await expect.poll(
    () => readPluginFromSqlite(approvedPluginSlug).downloadCount,
    { message: 'Only the successful retry should increment the real SQLite count' },
  ).toBe(expectedCount);
  expect(recordAttempts).toBe(2);

  await page.waitForTimeout(500);
  const finalPackagePopupCount = packagePopups.length;
  const finalPackageRequestCount = packageRequestCount;

  const detailAfter = await request.get(`${apiBaseUrl}/plugins/${before.id}`);
  expect(detailAfter.status()).toBe(200);
  expect(((await detailAfter.json()) as PublicPlugin).download_count).toBe(expectedCount);

  await Promise.all(packagePopups.map(async (popup) => {
    if (!popup.isClosed()) {
      await popup.close();
    }
  }));

  const observedSideEffects = {
    packagePopupsAfterFailure,
    packageRequestsAfterFailure: packageRequestsAfterFailure - packageRequestsBeforeFailure,
    finalPackagePopupCount,
    finalPackageRequestCount: finalPackageRequestCount - packageRequestsBeforeFailure,
  };
  const expectedSideEffects = {
    packagePopupsAfterFailure: 0,
    packageRequestsAfterFailure: 0,
    finalPackagePopupCount: 1,
    finalPackageRequestCount: 1,
  };
  const knownIssueSideEffects = {
    packagePopupsAfterFailure: 1,
    packageRequestsAfterFailure: 1,
    finalPackagePopupCount: 2,
    finalPackageRequestCount: 2,
  };
  const matchesExpectedContract = (
    JSON.stringify(observedSideEffects) === JSON.stringify(expectedSideEffects)
  );
  const matchesKnownIssue = (
    JSON.stringify(observedSideEffects) === JSON.stringify(knownIssueSideEffects)
  );
  if (matchesExpectedContract || matchesKnownIssue) {
    test.fail(
      true,
      'Project-N-E-K-O/N.E.K.O-PluginMarket#51: a failed record request still opens the package URL',
    );
  }
  expect(observedSideEffects).toEqual(expectedSideEffects);
});

test('unpublished plugin stays hidden and cannot record a download', async ({ page, request }) => {
  const unpublished = readPluginFromSqlite(unpublishedPluginSlug);
  expect(unpublished.status.toLowerCase()).not.toBe('approved');

  await page.goto('/#/plugins');
  await expect(page.getByRole('heading', { name: '所有插件' })).toBeVisible();
  await expect(page.getByText(unpublished.name, { exact: true })).toHaveCount(0);

  const detailResponse = await request.get(`${apiBaseUrl}/plugins/${unpublished.id}`);
  expect(detailResponse.status()).toBe(404);
  const downloadResponse = await request.post(`${apiBaseUrl}/plugins/${unpublished.id}/download`);
  expect(downloadResponse.status()).toBe(404);

  expect(readPluginFromSqlite(unpublishedPluginSlug).downloadCount).toBe(unpublished.downloadCount);

  await page.goto(`/#/plugin/${unpublished.id}`);
  await expect(page.getByRole('heading', { name: '插件未找到' })).toBeVisible();
  await expect(page.getByRole('button', { name: /安装插件|安装到 N\.E\.K\.O/ })).toHaveCount(0);
});
