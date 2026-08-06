import { expect, type Page, test } from '@playwright/test';

import {
  type LoginCredentials,
  loginThroughOry,
  marketToken,
} from './market-auth-helpers';

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  current_snapshot: {
    repo_url: string;
    plugin_name: string;
  } | null;
};

type SubmissionDetail = Submission & {
  events: Array<{ event_type: string }>;
};

type Paginated<T> = {
  items: T[];
};

type ObservedRequest = {
  requestId: string | undefined;
  status: number;
};

const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
} satisfies LoginCredentials;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/HMUG12/n.e.k.o_plugin_rvc_singer';

async function apiGet<T>(page: Page, pathname: string) {
  const response = await page.context().request.get(`${API_BASE_URL}${pathname}`, {
    headers: { authorization: `Bearer ${await marketToken(page)}` },
    timeout: 10_000,
  });
  const body = await response.text();
  expect(response.status(), `GET ${pathname}: ${body}`).toBe(200);
  return JSON.parse(body) as T;
}

test('an expired access token refreshes once and replays an upload write without duplicating the submission', async ({ page }) => {
  test.setTimeout(90_000);
  const pluginName = `Refresh Replay E2E ${Date.now().toString(36)}`;
  const draftRequests: ObservedRequest[] = [];
  const submitStatuses: number[] = [];
  const refreshStatuses: number[] = [];

  page.on('response', (response) => {
    const request = response.request();
    const url = new URL(response.url());
    if (request.method() === 'POST' && url.pathname === '/api/v1/review/submissions/drafts') {
      draftRequests.push({
        requestId: request.headers()['x-request-id'],
        status: response.status(),
      });
    }
    if (
      request.method() === 'POST'
      && /\/api\/v1\/review\/submissions\/\d+\/submit$/.test(url.pathname)
    ) {
      submitStatuses.push(response.status());
    }
    if (
      request.method() === 'POST'
      && url.pathname === '/oauth2/token'
      && request.postData()?.includes('grant_type=refresh_token')
    ) {
      refreshStatuses.push(response.status());
    }
  });

  await loginThroughOry(page, alice, '/upload');
  const sessionBeforeExpiry = await page.evaluate(() => ({
    accessToken: localStorage.getItem('token'),
    refreshToken: localStorage.getItem('refreshToken'),
  }));
  expect(sessionBeforeExpiry.accessToken).toBeTruthy();
  expect(sessionBeforeExpiry.refreshToken, 'Ory login must grant an offline refresh token').toBeTruthy();

  await page.getByLabel('仓库 URL').fill(repositoryUrl);
  await page.getByLabel('插件名称').fill(pluginName);
  await page.getByLabel('简介').fill('Exercises real browser refresh before a critical Market write.');
  await page.getByRole('combobox').filter({ has: page.getByText('选择分区') }).click();
  await page.getByRole('option', { name: '功能区' }).click();
  await page.getByRole('button', { name: '工具', exact: true }).click();

  await page.evaluate(() => localStorage.setItem('token', 'expired-access-token-for-refresh-e2e'));
  await page.getByRole('button', { name: '提交审核申请' }).click();
  await expect(page).toHaveURL(/#\/my\/plugins\?submission=\d+$/, { timeout: 60_000 });

  await expect.poll(() => refreshStatuses, {
    message: 'Hydra refresh grant should finish before the write is replayed',
    timeout: 10_000,
  }).toEqual([200]);
  expect(draftRequests.map(({ status }) => status)).toEqual([401, 201]);
  const draftRequestIds = draftRequests.map(({ requestId }) => requestId);
  expect(
    draftRequestIds.every((requestId) => (
      typeof requestId === 'string' && requestId.length > 0
    )),
    'The original write and its replay must both expose a non-empty request ID',
  ).toBe(true);
  expect(draftRequestIds[0]).toBe(draftRequestIds[1]);
  expect(submitStatuses).toEqual([200]);

  const sessionAfterRefresh = await page.evaluate(() => ({
    accessToken: localStorage.getItem('token'),
    refreshToken: localStorage.getItem('refreshToken'),
  }));
  expect(sessionAfterRefresh.accessToken).toBeTruthy();
  expect(sessionAfterRefresh.accessToken).not.toBe('expired-access-token-for-refresh-e2e');
  expect(sessionAfterRefresh.refreshToken).toBeTruthy();

  const mine = await apiGet<Paginated<Submission>>(
    page,
    `/review/submissions/mine?q=${encodeURIComponent(pluginName)}&page_size=100`,
  );
  const matches = mine.items.filter((item) => (
    item.current_snapshot?.repo_url === repositoryUrl
    && item.current_snapshot.plugin_name === pluginName
  ));
  expect(matches).toHaveLength(1);
  expect(matches[0]).toMatchObject({ status: 'submitted' });

  const detail = await apiGet<SubmissionDetail>(page, `/review/submissions/${matches[0].id}`);
  expect(detail.events.filter(({ event_type: eventType }) => eventType === 'submitted')).toHaveLength(1);
});

test('two tabs share one real refresh when the same access token expires', async ({ context, page }) => {
  test.setTimeout(60_000);
  await loginThroughOry(page, alice, '/my/plugins');
  const secondPage = await context.newPage();
  await secondPage.goto('/#/my/plugins');
  await expect(secondPage).toHaveURL(/#\/my\/plugins$/);

  const accessTokenBeforeRefresh = await marketToken(page);
  let forcedExpiredResponses = 0;
  const forcedExpiredPages: Page[] = [];
  let releaseExpiredResponses = () => {};
  const bothTabsReceivedExpiredResponse = new Promise<void>((resolve) => {
    releaseExpiredResponses = resolve;
  });
  const refreshStatuses: number[] = [];

  await context.route('**/api/v1/auth/me', async (route) => {
    if (forcedExpiredResponses < 2) {
      forcedExpiredPages.push(route.request().frame().page());
      const headers = {
        ...route.request().headers(),
        authorization: 'Bearer expired-cross-tab-access-token',
      };
      const response = await route.fetch({ headers });
      expect(response.status()).toBe(401);
      forcedExpiredResponses += 1;
      if (forcedExpiredResponses === 2) releaseExpiredResponses();
      await bothTabsReceivedExpiredResponse;
      await route.fulfill({ response });
      return;
    }
    await route.continue();
  });
  await context.route('**/oauth2/token', async (route) => {
    if (route.request().postData()?.includes('grant_type=refresh_token')) {
      await new Promise((resolve) => setTimeout(resolve, 300));
      const response = await route.fetch();
      refreshStatuses.push(response.status());
      await route.fulfill({ response });
      return;
    }
    await route.continue();
  });

  const firstTabRecovered = page.waitForResponse((response) => (
    response.status() === 200 && new URL(response.url()).pathname === '/api/v1/auth/me'
  ));
  const secondTabRecovered = secondPage.waitForResponse((response) => (
    response.status() === 200 && new URL(response.url()).pathname === '/api/v1/auth/me'
  ));
  await Promise.all([
    page.reload({ waitUntil: 'domcontentloaded' }),
    secondPage.reload({ waitUntil: 'domcontentloaded' }),
    firstTabRecovered,
    secondTabRecovered,
  ]);

  expect(forcedExpiredResponses).toBe(2);
  expect(forcedExpiredPages.filter((requestPage) => requestPage === page)).toHaveLength(1);
  expect(forcedExpiredPages.filter((requestPage) => requestPage === secondPage)).toHaveLength(1);
  expect(refreshStatuses).toEqual([200]);
  await expect.poll(() => marketToken(page)).not.toBe(accessTokenBeforeRefresh);
  await expect.poll(() => marketToken(secondPage)).not.toBe(accessTokenBeforeRefresh);
  await expect(page).toHaveURL(/#\/my\/plugins$/);
  await expect(secondPage).toHaveURL(/#\/my\/plugins$/);
});
