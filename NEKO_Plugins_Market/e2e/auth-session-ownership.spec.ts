import { expect, type Page, test } from '@playwright/test';

type EmailLoginCredentials = {
  email: string;
  password: string;
};

type Submission = {
  id: number;
  author_id: number;
  status: string;
};

const loginCredentials = {
  alice: {
    email: 'alice@neko-demo.com',
    password: 'password123',
  },
  pending: {
    email: 'pending@neko-demo.com',
    password: 'password123',
  },
} satisfies Record<string, EmailLoginCredentials>;

const MARKET_API_URL = process.env.E2E_MARKET_API_URL ?? 'http://localhost:8000/api/v1';

async function submitOryLogin(page: Page, credentials: EmailLoginCredentials) {
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page
    .locator('input[name="identifier"], input[name="traits.email"], input[type="email"]')
    .first()
    .fill(credentials.email);
  await page.locator('input[name="password"], input[type="password"]').first().fill(credentials.password);
  await page.locator('form').first().locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname !== '/auth');
  if (new URL(page.url()).pathname === '/oauth2/consent') {
    await page.getByRole('button', { name: '确认授权' }).click();
  }
}

async function loginThroughOry(page: Page, credentials: EmailLoginCredentials, next = '/my/plugins') {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await submitOryLogin(page, credentials);
  await expect(page).toHaveURL(new RegExp(`#${next.replace(/\//g, '\\/')}`));
  await expect.poll(
    () => page.evaluate(() => localStorage.getItem('token')),
    { message: 'Market access token should exist after Ory login' },
  ).toBeTruthy();
}

async function marketToken(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('token'));
  expect(token, 'Market access token should exist').toBeTruthy();
  return token as string;
}

test('anonymous upload redirects to Market login with its protected destination', async ({ page }) => {
  await page.goto('/#/upload');

  await expect(page).toHaveURL((url) => url.hash === '#/login?next=%2Fupload');
  await expect(page.getByRole('heading', { name: '授权 N.E.K.O. Market' })).toBeVisible();
});

test('a different Auth User cannot discover, read, or withdraw another author submission', async ({ browser, page }) => {
  await loginThroughOry(page, loginCredentials.alice);
  const aliceToken = await marketToken(page);
  const suffix = Date.now().toString(36);
  const draftResponse = await page.request.post(`${MARKET_API_URL}/review/submissions/drafts`, {
    headers: { authorization: `Bearer ${aliceToken}` },
    data: {
      repo_url: 'https://github.com/wislap/n.e.k.o_plugin_e2e_manual_demo',
      plugin_name: `Ownership E2E ${suffix}`,
      plugin_slug: 'e2e_manual_demo',
      description: 'Auth User ownership isolation browser E2E fixture.',
      tags: ['工具'],
      metadata: { source: 'auth_ownership_e2e' },
    },
  });
  expect(draftResponse.status()).toBe(201);
  const draft = await draftResponse.json() as Submission;

  const otherContext = await browser.newContext();
  const otherPage = await otherContext.newPage();
  try {
    await loginThroughOry(otherPage, loginCredentials.pending);
    const otherToken = await marketToken(otherPage);

    const mineResponse = await otherPage.request.get(`${MARKET_API_URL}/review/submissions/mine`, {
      headers: { authorization: `Bearer ${otherToken}` },
    });
    expect(mineResponse.status()).toBe(200);
    const mine = await mineResponse.json() as { items: Submission[] };
    expect(mine.items.map((submission) => submission.id)).not.toContain(draft.id);

    for (const [method, path] of [
      ['GET', `/review/submissions/${draft.id}`],
      ['POST', `/review/submissions/${draft.id}/withdraw`],
    ] as const) {
      const response = await otherPage.request.fetch(`${MARKET_API_URL}${path}`, {
        method,
        headers: { authorization: `Bearer ${otherToken}` },
        data: method === 'POST' ? { note: 'Unauthorized ownership probe' } : undefined,
      });
      expect(response.status()).toBe(403);
      await expect(response.json()).resolves.toEqual({ detail: '没有权限访问此提交申请' });
    }
  } finally {
    await otherContext.close();
    const cleanupResponse = await page.request.post(
      `${MARKET_API_URL}/review/submissions/${draft.id}/withdraw`,
      {
        headers: { authorization: `Bearer ${aliceToken}` },
        data: { note: 'Ownership E2E fixture cleanup' },
      },
    );
    expect(cleanupResponse.status()).toBe(200);
  }
});
