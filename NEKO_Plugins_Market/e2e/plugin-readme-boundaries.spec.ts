import { expect, test, type Page } from '@playwright/test';


const plugin = {
  id: 42,
  name: 'README Boundary Plugin',
  slug: 'readme_boundary',
  description: 'Core plugin details stay available independently of README.',
  short_description: 'README boundary fixture.',
  author_id: 7,
  author_name: 'fixture-author',
  author: {
    id: 7,
    username: 'fixture-author',
    display_name: 'Fixture Author',
    avatar_url: null,
  },
  latest_version: null,
  icon_url: null,
  repo_url: 'https://github.com/example/n.e.k.o_plugin_readme_boundary',
  readme: null,
  zone_id: 3,
  zone_slug: 'function',
  tags: ['tool'],
  download_count: 1,
  likes: 2,
  liked_by_current_user: false,
  rating_average: 0,
  rating_count: 0,
  status: 'approved',
  is_featured: 0,
  created_at: '2026-08-17T00:00:00Z',
  updated_at: '2026-08-17T00:00:00Z',
  published_at: '2026-08-17T00:00:00Z',
  ai_rating: null,
  admin_rating: null,
};


async function mockPluginApis(
  page: Page,
  readme: { status: number; body: unknown },
) {
  let readmeRequests = 0;
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    let status = 200;
    let body: unknown = {};
    if (path === `/api/v1/plugins/${plugin.id}`) {
      body = plugin;
    } else if (path === `/api/v1/plugins/${plugin.id}/readme`) {
      readmeRequests += 1;
      status = readme.status;
      body = readme.body;
    } else if (path === `/api/v1/plugins/${plugin.id}/versions`) {
      body = [];
    }
    await route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
  return () => readmeRequests;
}


test('version tab does not wait for or request repository README', async ({ page }) => {
  const readmeRequests = await mockPluginApis(page, {
    status: 503,
    body: { detail: 'GitHub temporarily unavailable' },
  });

  await page.goto(`/#/plugin/${plugin.id}?tab=versions`);

  await expect(page.getByRole('heading', { name: plugin.name })).toBeVisible();
  await expect(page.getByRole('tabpanel', { name: 'Version' })).toBeVisible();
  expect(readmeRequests()).toBe(0);
});


test('repository README resolves relative links and images at the approved commit', async ({ page }) => {
  const commit = 'a'.repeat(40);
  await mockPluginApis(page, {
    status: 200,
    body: {
      availability: 'available',
      content: '[Setup guide](docs/setup.md)\n\n![Logo](assets/logo.png)',
      repository_url: plugin.repo_url,
      source_ref: commit,
    },
  });

  await page.goto(`/#/plugin/${plugin.id}`);

  await expect(page.getByRole('link', { name: 'Setup guide' })).toHaveAttribute(
    'href',
    `${plugin.repo_url}/blob/${commit}/docs/setup.md`,
  );
  await expect(page.getByRole('img', { name: 'Logo' })).toHaveAttribute(
    'src',
    `https://raw.githubusercontent.com/example/n.e.k.o_plugin_readme_boundary/${commit}/assets/logo.png`,
  );
});
