import { expect, test, type Page } from '@playwright/test';

const COMMUNITY_URL = 'https://community.project-neko.cn/';

async function mockPublicApis(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = {};

    if (path === '/api/v1/plugins/stats') {
      body = {
        total_plugins: 0,
        total_downloads: 0,
        active_developers: 0,
        new_plugins_this_week: 0,
      };
    } else if (path === '/api/v1/zones') {
      body = [];
    } else if (/\/api\/v1\/plugins\/(featured|popular|newest)$/.test(path)) {
      body = [];
    } else if (path === '/api/v1/plugins') {
      body = {
        items: [],
        total: 0,
        page: 1,
        page_size: 20,
        total_pages: 0,
        has_next: false,
        has_prev: false,
      };
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
}

test('desktop and footer expose the N.E.K.O. community without leaving Market state', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockPublicApis(page);
  await page.goto('/#/');

  const headerCommunity = page.locator('header').getByRole('link', { name: '社区', exact: true });
  await expect(headerCommunity).toBeVisible();
  await expect(headerCommunity).toHaveAttribute('href', COMMUNITY_URL);
  await expect(headerCommunity).toHaveAttribute('target', '_blank');
  await expect(headerCommunity).toHaveAttribute('rel', /noopener/);

  const footerCommunity = page.locator('footer ul').getByRole('link', { name: 'N.E.K.O. 社区', exact: true });
  await expect(footerCommunity).toHaveAttribute('href', COMMUNITY_URL);
});

test('community navigation stays usable at the desktop breakpoint', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('neko.market.locale', 'en-US'));
  await page.setViewportSize({ width: 1024, height: 900 });
  await mockPublicApis(page);
  await page.goto('/#/');

  const menuButton = page.getByRole('button', { name: 'Open menu' });
  await expect(menuButton).toBeVisible();
  await menuButton.click();

  const mobileCommunity = page.getByRole('dialog').getByRole('link', {
    name: 'Community',
    exact: true,
  });
  await expect(mobileCommunity).toBeVisible();
  await expect(mobileCommunity).toHaveAttribute('href', COMMUNITY_URL);

  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(menuButton).toBeHidden();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('header').getByRole('link', {
    name: 'Community',
    exact: true,
  })).toBeVisible();

  const layout = await page.evaluate(() => ({
    viewportWidth: document.documentElement.clientWidth,
    documentWidth: document.documentElement.scrollWidth,
    logoWidth: document.querySelector('header img')?.getBoundingClientRect().width ?? 0,
  }));
  expect(layout.documentWidth).toBeLessThanOrEqual(layout.viewportWidth);
  expect(layout.logoWidth).toBeGreaterThan(80);
});
