import { createHash } from 'node:crypto';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  expect,
  type Page,
  type Request,
  type Response,
  test,
} from '@playwright/test';

type PluginFixture = {
  id: number;
  name: string;
  slug: string;
  status: string;
  downloadCount: number;
  versionId: number;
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

type RecordRequestLedgerEntry = {
  requestId: string | null;
  postData: string | null;
  responseStatuses: number[];
  finished: boolean;
  failed: boolean;
  failureText: string | null;
};

type PackageRequestLedgerEntry = {
  method: string;
  url: string;
  status: number;
  responseCompleted: boolean;
  responseFinished: boolean;
  responseClosed: boolean;
  bytesServed: number;
  sha256: string | null;
};

type PackageNavigationLedgerEntry = {
  method: string;
  url: string;
  responseStatuses: number[];
  responseSha256: string | null;
  finished: boolean;
  failed: boolean;
  failureText: string | null;
};

const apiBaseUrl = 'http://127.0.0.1:8000/api/v1';
const fixtureSlug = 'demo-game-lookup';
const packagePath = '/demo-game-lookup.neko-plugin';
const packageBytes = Buffer.from(
  'N.E.K.O response-loss download E2E fixture\nversion=1.0.0\n',
  'utf8',
);
const packageSha256 = createHash('sha256').update(packageBytes).digest('hex');
const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const marketRoot = path.resolve(frontendRoot, '..');

let packageServer: Server | null = null;
let packageUrl = '';
let originalFixture: PluginFixture | null = null;
const packageServerLedger: PackageRequestLedgerEntry[] = [];

function databasePath() {
  const databaseUrl = process.env.DATABASE_URL ?? 'sqlite+aiosqlite:///./plugin_market.db';
  const prefix = 'sqlite+aiosqlite:///';
  if (!databaseUrl.startsWith(prefix)) {
    throw new Error(`Download response-loss E2E requires SQLite, received: ${databaseUrl}`);
  }
  const rawPath = databaseUrl.slice(prefix.length).split('?', 1)[0];
  return path.isAbsolute(rawPath) ? rawPath : path.resolve(marketRoot, rawPath);
}

function readPluginFromSqlite(slug: string): PluginFixture {
  const database = new DatabaseSync(databasePath(), { readOnly: true });
  try {
    database.exec('PRAGMA busy_timeout = 5000');
    const row = database.prepare(`
      SELECT plugin.id, plugin.name, plugin.slug, plugin.status,
             plugin.download_count AS downloadCount,
             version.id AS versionId,
             version.package_url AS packageUrl,
             version.package_sha256 AS packageSha256
      FROM plugins AS plugin
      JOIN versions AS version
        ON version.plugin_id = plugin.id
       AND version.channel = 'stable'
       AND version.is_latest = 1
      WHERE plugin.slug = ?
    `).get(slug) as PluginFixture | undefined;
    if (!row) throw new Error(`Seeded plugin fixture not found: ${slug}`);
    return row;
  } finally {
    database.close();
  }
}

function updatePackageFixture(
  fixture: PluginFixture,
  nextPackageUrl: string,
  nextPackageSha256: string,
  nextDownloadCount: number,
) {
  const database = new DatabaseSync(databasePath());
  try {
    database.exec('PRAGMA busy_timeout = 5000');
    database.exec('BEGIN IMMEDIATE');
    const versionResult = database.prepare(`
      UPDATE versions
      SET package_url = ?, package_sha256 = ?
      WHERE id = ?
    `).run(nextPackageUrl, nextPackageSha256, fixture.versionId);
    const pluginResult = database.prepare(`
      UPDATE plugins
      SET download_count = ?
      WHERE id = ?
    `).run(nextDownloadCount, fixture.id);
    if (versionResult.changes !== 1 || pluginResult.changes !== 1) {
      throw new Error(
        `Fixture update mismatch: version=${versionResult.changes}, plugin=${pluginResult.changes}`,
      );
    }
    database.exec('COMMIT');
  } catch (error) {
    database.exec('ROLLBACK');
    throw error;
  } finally {
    database.close();
  }
}

function formatDownloadCount(count: number) {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`;
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}K`;
  return String(count);
}

async function runBestEffortWithin(action: () => Promise<unknown>, timeoutMs = 2_000) {
  await Promise.race([
    action().then(() => undefined).catch(() => undefined),
    new Promise<void>((resolve) => setTimeout(resolve, timeoutMs)),
  ]);
}

test.beforeAll(async () => {
  // This fixture mutates and restores one seeded row. It is intentionally
  // supported only by scripts/test_all_e2e.sh's fresh, isolated SQLite runner.
  originalFixture = readPluginFromSqlite(fixtureSlug);
  expect(originalFixture.status.toLowerCase()).toBe('approved');

  packageServer = createServer((request, response) => {
    const entry: PackageRequestLedgerEntry = {
      method: request.method ?? '',
      url: request.url ?? '',
      status: 404,
      responseCompleted: false,
      responseFinished: false,
      responseClosed: false,
      bytesServed: 0,
      sha256: null,
    };
    packageServerLedger.push(entry);
    response.once('finish', () => {
      entry.responseFinished = true;
    });
    response.once('close', () => {
      entry.responseClosed = true;
    });
    if (request.method !== 'GET' || request.url !== packagePath) {
      response.writeHead(404).end(() => {
        entry.responseCompleted = true;
      });
      return;
    }
    entry.status = 200;
    response.writeHead(200, {
      'Content-Type': 'application/octet-stream',
      'Content-Length': String(packageBytes.length),
      Connection: 'close',
      'X-Package-SHA256': packageSha256,
    });
    response.end(packageBytes, () => {
      entry.responseCompleted = true;
      entry.bytesServed = packageBytes.length;
      entry.sha256 = packageSha256;
    });
  });
  await new Promise<void>((resolve, reject) => {
    packageServer?.once('error', reject);
    packageServer?.listen(0, '127.0.0.1', resolve);
  });
  const address = packageServer.address() as AddressInfo;
  packageUrl = `http://127.0.0.1:${address.port}${packagePath}`;
  updatePackageFixture(
    originalFixture,
    packageUrl,
    packageSha256,
    originalFixture.downloadCount,
  );
});

test.afterAll(async () => {
  if (originalFixture !== null) {
    updatePackageFixture(
      originalFixture,
      originalFixture.packageUrl,
      originalFixture.packageSha256,
      originalFixture.downloadCount,
    );
  }
  if (packageServer !== null) {
    const serverToClose = packageServer;
    serverToClose.closeAllConnections();
    await runBestEffortWithin(() => new Promise<void>((resolve, reject) => {
      serverToClose.close((error) => error ? reject(error) : resolve());
    }));
  }
});

test('a committed download with a lost response opens one package and never auto-retries', async ({
  context,
  page,
  request,
}) => {
  test.setTimeout(60_000);
  const before = readPluginFromSqlite(fixtureSlug);
  expect(before).toMatchObject({
    status: expect.stringMatching(/^approved$/i),
    packageUrl,
    packageSha256,
  });
  const publicBeforeResponse = await request.get(`${apiBaseUrl}/plugins/${before.id}`);
  expect(publicBeforeResponse.status()).toBe(200);
  const publicBefore = await publicBeforeResponse.json() as PublicPlugin;
  expect(publicBefore).toMatchObject({
    id: before.id,
    slug: fixtureSlug,
    download_count: before.downloadCount,
    latest_version: {
      package_url: packageUrl,
      package_sha256: packageSha256,
    },
  });

  const recordPath = `/api/v1/plugins/${before.id}/download`;
  const recordRoute = `**${recordPath}`;
  const recordLedger: RecordRequestLedgerEntry[] = [];
  const recordByRequest = new Map<Request, RecordRequestLedgerEntry>();
  const popupLedger: Page[] = [];
  const packageNavigationLedger: PackageNavigationLedgerEntry[] = [];
  const packageByRequest = new Map<Request, PackageNavigationLedgerEntry>();
  let pendingRecordRequests = 0;
  let pendingPackageRequests = 0;
  let interceptedRecordRequests = 0;
  let upstreamStatus: number | null = null;
  let upstreamBody = '';
  let upstreamRequestId: string | null = null;
  let routeInstalled = false;
  let listenersInstalled = false;
  let packageServerBaseline = 0;

  const isRecordPost = (browserRequest: Request) => (
    browserRequest.method() === 'POST'
    && new URL(browserRequest.url()).pathname === recordPath
  );
  const onRequest = (browserRequest: Request) => {
    if (!isRecordPost(browserRequest)) return;
    const entry: RecordRequestLedgerEntry = {
      requestId: browserRequest.headers()['x-request-id'] ?? null,
      postData: browserRequest.postData(),
      responseStatuses: [],
      finished: false,
      failed: false,
      failureText: null,
    };
    recordLedger.push(entry);
    recordByRequest.set(browserRequest, entry);
    pendingRecordRequests += 1;
  };
  const onResponse = (browserResponse: Response) => {
    const entry = recordByRequest.get(browserResponse.request());
    if (entry) entry.responseStatuses.push(browserResponse.status());
  };
  const settleRequest = (browserRequest: Request, failed: boolean) => {
    const entry = recordByRequest.get(browserRequest);
    if (!entry || entry.finished || entry.failed) return;
    entry.finished = !failed;
    entry.failed = failed;
    entry.failureText = failed ? browserRequest.failure()?.errorText ?? null : null;
    pendingRecordRequests -= 1;
  };
  const onRequestFinished = (browserRequest: Request) => settleRequest(browserRequest, false);
  const onRequestFailed = (browserRequest: Request) => settleRequest(browserRequest, true);
  const onPopup = (popup: Page) => popupLedger.push(popup);
  const onContextRequest = (browserRequest: Request) => {
    if (browserRequest.isNavigationRequest() && browserRequest.url() === packageUrl) {
      const entry: PackageNavigationLedgerEntry = {
        method: browserRequest.method(),
        url: browserRequest.url(),
        responseStatuses: [],
        responseSha256: null,
        finished: false,
        failed: false,
        failureText: null,
      };
      packageNavigationLedger.push(entry);
      packageByRequest.set(browserRequest, entry);
      pendingPackageRequests += 1;
    }
  };
  const onContextResponse = (browserResponse: Response) => {
    const entry = packageByRequest.get(browserResponse.request());
    if (entry) {
      entry.responseStatuses.push(browserResponse.status());
      entry.responseSha256 = browserResponse.headers()['x-package-sha256'] ?? null;
    }
  };
  const settlePackageRequest = (browserRequest: Request, failed: boolean) => {
    const entry = packageByRequest.get(browserRequest);
    if (!entry || entry.finished || entry.failed) return;
    entry.finished = !failed;
    entry.failed = failed;
    entry.failureText = failed ? browserRequest.failure()?.errorText ?? null : null;
    pendingPackageRequests -= 1;
  };
  const onContextRequestFinished = (browserRequest: Request) => (
    settlePackageRequest(browserRequest, false)
  );
  const onContextRequestFailed = (browserRequest: Request) => (
    settlePackageRequest(browserRequest, true)
  );
  const stableLedgerSnapshot = () => JSON.stringify({
    recordLedger,
    pendingRecordRequests,
    popupCount: popupLedger.length,
    packageNavigationLedger,
    pendingPackageRequests,
    packageServerRequests: packageServerLedger.slice(packageServerBaseline),
    sqliteDownloadCount: readPluginFromSqlite(fixtureSlug).downloadCount,
  });

  try {
    await page.goto(`/#/plugin/${before.id}`);
    await expect(page.getByRole('heading', { name: before.name }).first()).toBeVisible();
    const downloadStat = page.getByText('次下载', { exact: true }).locator('..');
    await expect(downloadStat.getByText(
      formatDownloadCount(before.downloadCount),
      { exact: true },
    )).toBeVisible();
    const downloadButton = page.getByRole('button', {
      name: /^(安装插件|安装到 N\.E\.K\.O)$/,
    });
    await expect(downloadButton).toBeEnabled();

    page.on('request', onRequest);
    page.on('response', onResponse);
    page.on('requestfinished', onRequestFinished);
    page.on('requestfailed', onRequestFailed);
    page.on('popup', onPopup);
    context.on('request', onContextRequest);
    context.on('response', onContextResponse);
    context.on('requestfinished', onContextRequestFinished);
    context.on('requestfailed', onContextRequestFailed);
    listenersInstalled = true;

    let resolveCommitted!: () => void;
    let rejectCommitted!: (error: unknown) => void;
    const committedPromise = new Promise<void>((resolve, reject) => {
      resolveCommitted = resolve;
      rejectCommitted = reject;
    });
    await page.route(recordRoute, async (route) => {
      if (!isRecordPost(route.request())) {
        await route.continue();
        return;
      }
      interceptedRecordRequests += 1;
      try {
        const upstream = await route.fetch();
        upstreamStatus = upstream.status();
        upstreamBody = await upstream.text();
        upstreamRequestId = upstream.headers()['x-request-id'] ?? null;
        if (upstreamStatus !== 200) {
          await route.fulfill({ response: upstream, body: upstreamBody });
          rejectCommitted(new Error(`real download POST returned ${upstreamStatus}: ${upstreamBody}`));
          return;
        }
        await route.abort('connectionreset');
        resolveCommitted();
      } catch (error) {
        rejectCommitted(error);
        await route.abort('failed').catch(() => undefined);
      }
    });
    routeInstalled = true;

    const failedRecordPromise = page.waitForEvent('requestfailed', { predicate: isRecordPost });
    const popupPromise = page.waitForEvent('popup');
    const packageNavigationPromise = context.waitForEvent('request', {
      predicate: (browserRequest) => (
        browserRequest.isNavigationRequest() && browserRequest.url() === packageUrl
      ),
    });
    packageServerBaseline = packageServerLedger.length;
    await downloadButton.click();
    const [
      ,
      failedRecord,
      popup,
      packageNavigation,
    ] = await Promise.all([
      committedPromise,
      failedRecordPromise,
      popupPromise,
      packageNavigationPromise,
    ]);

    expect(failedRecord.failure()?.errorText).toMatch(/ERR_CONNECTION_RESET|ERR_FAILED/);
    expect(packageNavigation.frame().page()).toBe(popup);
    await expect(downloadButton).toBeEnabled();
    await expect.poll(() => ({
      pendingRecordRequests,
      pendingPackageRequests,
    })).toEqual({ pendingRecordRequests: 0, pendingPackageRequests: 0 });
    await expect.poll(() => packageServerLedger.length).toBe(packageServerBaseline + 1);
    await expect.poll(() => packageServerLedger[packageServerBaseline]).toMatchObject({
      responseCompleted: true,
      responseFinished: true,
      responseClosed: true,
    });
    await expect.poll(() => readPluginFromSqlite(fixtureSlug).downloadCount)
      .toBe(before.downloadCount + 1);

    expect(interceptedRecordRequests).toBe(1);
    expect(upstreamStatus).toBe(200);
    expect(JSON.parse(upstreamBody)).toEqual({
      message: '下载记录已更新',
      success: true,
    });
    expect(recordLedger).toEqual([
      {
        requestId: expect.stringMatching(/^web-/),
        postData: null,
        responseStatuses: [],
        finished: false,
        failed: true,
        failureText: expect.stringMatching(/ERR_CONNECTION_RESET|ERR_FAILED/),
      },
    ]);
    expect(upstreamRequestId).toBe(recordLedger[0]?.requestId);
    expect(popupLedger).toEqual([popup]);
    expect(packageNavigationLedger).toEqual([
      {
        method: 'GET',
        url: packageUrl,
        responseStatuses: [200],
        responseSha256: packageSha256,
        finished: false,
        failed: true,
        failureText: 'net::ERR_ABORTED',
      },
    ]);
    expect(packageServerLedger.slice(packageServerBaseline)).toEqual([
      {
        method: 'GET',
        url: packagePath,
        status: 200,
        responseCompleted: true,
        responseFinished: true,
        responseClosed: true,
        bytesServed: packageBytes.length,
        sha256: packageSha256,
      },
    ]);

    // Chromium's window.open binary navigation does not reliably emit a
    // Playwright download event. Read the same package URL independently so
    // the package bytes remain a separate fact from the browser event ledger.
    const independentPackageResponse = await request.get(packageUrl);
    expect(independentPackageResponse.status()).toBe(200);
    expect(independentPackageResponse.headers()['x-package-sha256']).toBe(packageSha256);
    const independentlyReadBytes = await independentPackageResponse.body();
    expect(independentlyReadBytes.equals(packageBytes)).toBe(true);
    expect(createHash('sha256').update(independentlyReadBytes).digest('hex'))
      .toBe(packageSha256);
    await expect.poll(() => packageServerLedger.length).toBe(packageServerBaseline + 2);
    await expect.poll(() => packageServerLedger[packageServerBaseline + 1]).toMatchObject({
      responseCompleted: true,
      responseFinished: true,
      responseClosed: true,
    });
    expect(packageServerLedger.slice(packageServerBaseline)).toEqual([
      {
        method: 'GET',
        url: packagePath,
        status: 200,
        responseCompleted: true,
        responseFinished: true,
        responseClosed: true,
        bytesServed: packageBytes.length,
        sha256: packageSha256,
      },
      {
        method: 'GET',
        url: packagePath,
        status: 200,
        responseCompleted: true,
        responseFinished: true,
        responseClosed: true,
        bytesServed: packageBytes.length,
        sha256: packageSha256,
      },
    ]);

    // The browser cannot know that the non-idempotent POST committed. It keeps
    // the current view stale, opens the package once, and must not auto-retry.
    await expect(downloadStat.getByText(
      formatDownloadCount(before.downloadCount),
      { exact: true },
    )).toBeVisible();
    const publicAfterResponse = await request.get(`${apiBaseUrl}/plugins/${before.id}`);
    expect(publicAfterResponse.status()).toBe(200);
    expect((await publicAfterResponse.json() as PublicPlugin).download_count)
      .toBe(before.downloadCount + 1);

    const firstStableSnapshot = stableLedgerSnapshot();
    await page.waitForTimeout(500);
    const secondStableSnapshot = stableLedgerSnapshot();
    expect(secondStableSnapshot).toBe(firstStableSnapshot);
    await page.waitForTimeout(500);
    expect(stableLedgerSnapshot()).toBe(secondStableSnapshot);

    await page.reload();
    await expect(page.getByRole('heading', { name: before.name }).first()).toBeVisible();
    await expect(page.getByText('次下载', { exact: true }).locator('..').getByText(
      formatDownloadCount(before.downloadCount + 1),
      { exact: true },
    )).toBeVisible();
    const finalPublicResponse = await request.get(`${apiBaseUrl}/plugins/${before.id}`);
    expect(finalPublicResponse.status()).toBe(200);
    expect((await finalPublicResponse.json() as PublicPlugin).download_count)
      .toBe(before.downloadCount + 1);
    expect(pendingRecordRequests).toBe(0);
    expect(pendingPackageRequests).toBe(0);
    expect(stableLedgerSnapshot()).toBe(secondStableSnapshot);
  } finally {
    if (routeInstalled) {
      await runBestEffortWithin(() => page.unroute(recordRoute));
    }
    if (listenersInstalled) {
      page.off('request', onRequest);
      page.off('response', onResponse);
      page.off('requestfinished', onRequestFinished);
      page.off('requestfailed', onRequestFailed);
      page.off('popup', onPopup);
      context.off('request', onContextRequest);
      context.off('response', onContextResponse);
      context.off('requestfinished', onContextRequestFinished);
      context.off('requestfailed', onContextRequestFailed);
    }
    await Promise.all(popupLedger.map(async (popup) => {
      if (!popup.isClosed()) await runBestEffortWithin(() => popup.close());
    }));
  }
});
