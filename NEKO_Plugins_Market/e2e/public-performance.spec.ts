import { expect, test, type Page } from '@playwright/test';

async function mockPublicCatalog(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = {};

    if (url.pathname === '/api/v1/plugins') {
      body = {
        items: [],
        total: 0,
        page: Number(url.searchParams.get('page') ?? '1'),
        page_size: Number(url.searchParams.get('page_size') ?? '20'),
        total_pages: 0,
        has_next: false,
        has_prev: false,
      };
    } else if (url.pathname === '/api/v1/plugins/stats') {
      body = {
        total_plugins: 0,
        total_downloads: 0,
        active_developers: 0,
        new_plugins_this_week: 0,
      };
    } else if (url.pathname === '/api/v1/zones') {
      body = [];
    } else if (/\/api\/v1\/plugins\/(featured|popular|newest)$/.test(url.pathname)) {
      body = [];
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
}

test('public navigation mounts the destination without waiting for the old page to exit', async ({ page }) => {
  await mockPublicCatalog(page);
  await page.goto('/#/');
  await expect(page.getByRole('heading', { name: /插件市场/ })).toBeVisible();

  const navigated = page.waitForURL(/#\/plugins$/);
  await page.evaluate(() => {
    window.location.hash = '/plugins';
  });
  await navigated;

  await expect(page.getByRole('heading', { name: '所有插件' })).toHaveCount(1);
});

test('reduced-motion users do not run the decorative hero canvas', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await mockPublicCatalog(page);
  await page.goto('/#/');

  await expect(page.getByRole('heading', { name: /插件市场/ })).toBeVisible();
  await expect(page.locator('main canvas, section canvas')).toHaveCount(0);
});

test('hero animation stops drawing while the page is hidden', async ({ page }) => {
  await page.addInitScript(() => {
    const trackedWindow = window as typeof window & { __heroDrawCount: number };
    trackedWindow.__heroDrawCount = 0;
    const originalClearRect = CanvasRenderingContext2D.prototype.clearRect;
    CanvasRenderingContext2D.prototype.clearRect = function (...args) {
      trackedWindow.__heroDrawCount += 1;
      return originalClearRect.apply(this, args);
    };
  });
  await mockPublicCatalog(page);
  await page.goto('/#/');
  await expect(page.getByRole('heading', { name: /插件市场/ })).toBeVisible();
  await expect.poll(() => page.evaluate(
    () => (window as typeof window & { __heroDrawCount: number }).__heroDrawCount,
  )).toBeGreaterThan(0);

  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  const pausedAt = await page.evaluate(
    () => (window as typeof window & { __heroDrawCount: number }).__heroDrawCount,
  );
  await page.waitForTimeout(250);
  expect(await page.evaluate(
    () => (window as typeof window & { __heroDrawCount: number }).__heroDrawCount,
  )).toBe(pausedAt);
});

test('plugin detail loads once and does not probe the desktop client before install intent', async ({ page }) => {
  const catalogResponse = await page.request.get('http://127.0.0.1:8000/api/v1/plugins?page_size=1');
  expect(catalogResponse.ok()).toBeTruthy();
  const catalog = await catalogResponse.json() as { items: Array<{ id: number; name: string }> };
  const plugin = catalog.items[0];
  expect(plugin).toBeTruthy();

  let detailRequests = 0;
  let detailResponses = 0;
  const desktopProbeRequests: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname === `/api/v1/plugins/${plugin.id}`) detailRequests += 1;
    if (url.hostname === '127.0.0.1' && /^4891[1-5]$/.test(url.port)) {
      desktopProbeRequests.push(request.url());
    }
  });
  page.on('response', (response) => {
    if (new URL(response.url()).pathname === `/api/v1/plugins/${plugin.id}` && response.ok()) {
      detailResponses += 1;
    }
  });

  await page.goto(`/#/plugin/${plugin.id}?tab=versions`);
  await expect(page.getByRole('heading', { name: plugin.name }).first()).toBeVisible();
  await page.waitForLoadState('networkidle');

  expect(detailRequests).toBeLessThanOrEqual(2);
  expect(detailResponses).toBe(1);
  expect(desktopProbeRequests).toEqual([]);
});

test('home statistics use the aggregate endpoint instead of downloading the catalog', async ({ page }) => {
  const requestedPaths: string[] = [];
  page.on('request', (request) => requestedPaths.push(new URL(request.url()).pathname));
  await mockPublicCatalog(page);

  await page.goto('/#/');
  await expect(page.getByRole('heading', { name: /插件市场/ })).toBeVisible();
  await page.waitForLoadState('networkidle');

  expect(requestedPaths).toContain('/api/v1/plugins/stats');
  expect(requestedPaths.filter((path) => path === '/api/v1/plugins')).toEqual([]);
});

test('home defers below-fold catalog requests until their sections enter view', async ({ page }) => {
  const requestedPaths: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (/\/api\/v1\/(zones|plugins\/(popular|newest))$/.test(path)) requestedPaths.push(path);
  });
  await mockPublicCatalog(page);

  await page.goto('/#/');
  await expect(page.getByRole('heading', { name: /插件市场/ })).toBeVisible();
  await page.waitForTimeout(250);
  expect(requestedPaths).toEqual([]);

  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect.poll(() => new Set(requestedPaths).size).toBe(3);
  expect([...new Set(requestedPaths)].sort()).toEqual([
    '/api/v1/plugins/newest',
    '/api/v1/plugins/popular',
    '/api/v1/zones',
  ]);
});
test('returning to a recently viewed plugin reuses its public detail', async ({ page }) => {
  const catalogResponse = await page.request.get('http://127.0.0.1:8000/api/v1/plugins?page_size=1');
  const catalog = await catalogResponse.json() as { items: Array<{ id: number; name: string }> };
  const plugin = catalog.items[0];
  let detailRequests = 0;
  let detailResponses = 0;
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === `/api/v1/plugins/${plugin.id}`) {
      detailRequests += 1;
    }
  });
  page.on('response', (response) => {
    if (new URL(response.url()).pathname === `/api/v1/plugins/${plugin.id}` && response.ok()) {
      detailResponses += 1;
    }
  });

  await page.goto(`/#/plugin/${plugin.id}`);
  await expect(page.getByRole('heading', { name: plugin.name }).first()).toBeVisible();
  await page.evaluate(() => { window.location.hash = '/plugins'; });
  await expect(page.getByRole('heading', { name: '所有插件' })).toBeVisible();
  await page.evaluate((pluginId) => { window.location.hash = `/plugin/${pluginId}?tab=versions`; }, plugin.id);
  await expect(page.getByRole('heading', { name: plugin.name }).first()).toBeVisible();

  expect(detailRequests).toBeLessThanOrEqual(2);
  expect(detailResponses).toBe(1);
});

test('an auth session change discards personalized plugin cache', async ({ page }) => {
  const catalogResponse = await page.request.get('http://127.0.0.1:8000/api/v1/plugins?page_size=1');
  const catalog = await catalogResponse.json() as { items: Array<{ id: number; name: string }> };
  const plugin = catalog.items[0];
  const detailResponse = await page.request.get(`http://127.0.0.1:8000/api/v1/plugins/${plugin.id}`);
  const rawDetail = await detailResponse.json() as Record<string, unknown>;
  let detailRequests = 0;
  let likedByCurrentUser = true;

  await page.route(`**/api/v1/plugins/${plugin.id}`, async (route) => {
    detailRequests += 1;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ...rawDetail,
        liked_by_current_user: likedByCurrentUser,
      }),
    });
  });

  await page.goto(`/#/plugin/${plugin.id}?tab=versions`);
  await expect(page.getByRole('button', { name: '已点赞', exact: true })).toBeVisible();
  const requestsBeforeReset = detailRequests;
  likedByCurrentUser = false;
  await page.evaluate(() => window.dispatchEvent(new Event('auth:changed')));

  await expect.poll(() => detailRequests).toBeGreaterThan(requestsBeforeReset);
  await expect(page.getByRole('button', { name: '点赞', exact: true })).toBeVisible();
});

test('download mutation remains visible when returning to a cached detail', async ({ page }) => {
  await page.addInitScript(() => {
    window.open = () => null;
  });
  const catalogResponse = await page.request.get('http://127.0.0.1:8000/api/v1/plugins?page_size=1');
  const catalog = await catalogResponse.json() as { items: Array<{ id: number; name: string }> };
  const plugin = catalog.items[0];
  const detailResponse = await page.request.get(`http://127.0.0.1:8000/api/v1/plugins/${plugin.id}`);
  const rawDetail = await detailResponse.json() as Record<string, unknown>;
  let detailRequests = 0;

  await page.route(`**/api/v1/plugins/${plugin.id}`, async (route) => {
    detailRequests += 1;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ...rawDetail,
        download_count: 41,
        latest_version: {
          version: '1.0.0',
          channel: 'stable',
          package_url: 'https://example.test/plugin.zip',
          package_sha256: 'a'.repeat(64),
          payload_hash: null,
          verification_status: 'verified',
          verification_summary: null,
          created_at: '2026-08-17T00:00:00Z',
        },
      }),
    });
  });
  await page.route(`**/api/v1/plugins/${plugin.id}/download`, (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ success: true, message: 'ok' }),
  }));

  await page.goto(`/#/plugin/${plugin.id}?tab=versions`);
  await expect(page.getByText('41', { exact: true })).toBeVisible();
  const detailRequestsAfterInitialLoad = detailRequests;
  await page.getByRole('button', { name: '安装插件', exact: true }).click();
  await expect(page.getByText('42', { exact: true })).toBeVisible();
  await page.evaluate(() => { window.location.hash = '/plugins'; });
  await expect(page.getByRole('heading', { name: '所有插件' })).toBeVisible();
  await page.evaluate((pluginId) => {
    window.location.hash = `/plugin/${pluginId}?tab=versions`;
  }, plugin.id);

  await expect(page.getByText('42', { exact: true })).toBeVisible();
  expect(detailRequests).toBe(detailRequestsAfterInitialLoad);
});

test('catalog cards stay visible after their first entrance animation completes', async ({ page }) => {
  await page.goto('/#/plugins');
  const cards = page.locator('main article');
  await expect(cards.first()).toBeVisible();

  await page.waitForTimeout(1_100);
  const opacities = await cards.evaluateAll((nodes) => nodes.map((node) => (
    Number(getComputedStyle(node.parentElement ?? node).opacity)
  )));

  expect(opacities.length).toBeGreaterThan(0);
  expect(opacities.every((opacity) => opacity >= 0.99)).toBe(true);
});
test('live catalog search debounces server requests', async ({ page }) => {
  const searchedQueries: string[] = [];
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = {};
    if (url.pathname === '/api/v1/plugins') {
      const query = url.searchParams.get('q');
      if (query) searchedQueries.push(query);
      body = {
        items: [], total: 0, page: 1, page_size: 9,
        total_pages: 0, has_next: false, has_prev: false,
      };
    } else if (url.pathname === '/api/v1/plugins/stats') {
      body = { total_plugins: 0, total_downloads: 0, active_developers: 0, new_plugins_this_week: 0 };
    } else if (url.pathname === '/api/v1/zones') {
      body = [];
    } else if (/\/api\/v1\/plugins\/(featured|popular|newest)$/.test(url.pathname)) {
      body = [];
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });

  await page.goto('/#/plugins');
  const search = page.getByPlaceholder('搜索插件…').first();
  await search.fill('needle');

  await expect.poll(() => [...new Set(searchedQueries)]).toEqual(['needle']);
});

test('catalog controls issue a paged server query and keep current cards while the next page loads', async ({ page }) => {
  const catalogResponse = await page.request.get('http://127.0.0.1:8000/api/v1/plugins?page_size=1');
  const catalog = await catalogResponse.json() as { items: Array<Record<string, unknown>> };
  const firstPlugin = catalog.items[0];
  const secondPlugin = {
    ...firstPlugin,
    id: Number(firstPlugin.id) + 10_000,
    name: '第二页性能插件',
    slug: 'second-page-performance-plugin',
  };
  const requestedQueries: URLSearchParams[] = [];
  let releaseSecondPage: (() => void) | undefined;
  const secondPageGate = new Promise<void>((resolve) => { releaseSecondPage = resolve; });

  await page.route('**/api/v1/plugins?*', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== '/api/v1/plugins') {
      await route.continue();
      return;
    }
    requestedQueries.push(new URLSearchParams(url.search));
    const requestedPage = Number(url.searchParams.get('page') ?? '1');
    if (requestedPage === 2) await secondPageGate;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [requestedPage === 2 ? secondPlugin : firstPlugin],
        total: 18,
        page: requestedPage,
        page_size: 9,
        total_pages: 2,
        has_next: requestedPage === 1,
        has_prev: requestedPage === 2,
      }),
    });
  });

  await page.goto('/#/plugins?search=plugin&zone=tool&sort=likes');
  await expect(page.getByText(String(firstPlugin.name))).toBeVisible();
  const initialQuery = requestedQueries[0];
  expect(Object.fromEntries(initialQuery)).toMatchObject({
    q: 'plugin',
    zone: 'tool',
    sort_by: 'likes',
    page: '1',
    page_size: '9',
  });
  await expect.poll(() => requestedQueries.some(
    (params) => params.get('page') === '2',
  )).toBe(true);

  await page.getByRole('button', { name: '2', exact: true }).click();
  await expect(page).toHaveURL(/page=2/);
  await expect(page.getByText(String(firstPlugin.name))).toBeVisible();
  await expect(page.locator('[aria-busy="true"]')).toBeVisible();
  releaseSecondPage?.();

  await expect(page.getByText('第二页性能插件')).toBeVisible();
});

test('large catalogs render a bounded pagination window', async ({ page }) => {
  const catalogResponse = await page.request.get('http://127.0.0.1:8000/api/v1/plugins?page_size=1');
  const catalog = await catalogResponse.json() as { items: Array<Record<string, unknown>> };

  await page.route('**/api/v1/plugins?*', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== '/api/v1/plugins') {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: catalog.items,
        total: 90_000,
        page: 5_000,
        page_size: 9,
        total_pages: 10_000,
        has_next: true,
        has_prev: true,
      }),
    });
  });

  await page.goto('/#/plugins?page=5000');
  const pagination = page.getByRole('navigation', { name: '插件分页' });
  await expect(pagination).toBeVisible();
  await expect(pagination.getByRole('button')).toHaveCount(7);
  await expect(pagination.getByText('…')).toHaveCount(2);
});
