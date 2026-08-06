import { expect, test } from '@playwright/test';

import {
  type LoginCredentials,
  loginThroughOry,
} from './market-auth-helpers';

type StoredMarketSession = {
  accessToken: string | null;
  refreshToken: string | null;
  sessionSource: string | null;
  currentUser: string | null;
};

type RevokeObservation = {
  status: number;
  token: string | null;
  tokenTypeHint: string | null;
};

const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
} satisfies LoginCredentials;

const emptyMarketSession = {
  accessToken: null,
  refreshToken: null,
  sessionSource: null,
  currentUser: null,
} satisfies StoredMarketSession;

function storedMarketSession() {
  return {
    accessToken: localStorage.getItem('token'),
    refreshToken: localStorage.getItem('refreshToken'),
    sessionSource: localStorage.getItem('oryAuthSessionSource'),
    currentUser: localStorage.getItem('currentUser'),
  } satisfies StoredMarketSession;
}

test('cancelling Market authorization clears both tabs without ending the Ory login session', async ({ context, page }) => {
  test.setTimeout(60_000);
  const marketLogoutStatuses: number[] = [];
  const hydraRevocations: RevokeObservation[] = [];

  context.on('response', (response) => {
    const request = response.request();
    const url = new URL(response.url());
    if (
      request.method() === 'POST'
      && url.pathname === '/api/v1/auth/logout'
    ) {
      marketLogoutStatuses.push(response.status());
    }
    if (
      request.method() === 'POST'
      && url.pathname === '/oauth2/revoke'
    ) {
      const form = new URLSearchParams(request.postData() ?? '');
      hydraRevocations.push({
        status: response.status(),
        token: form.get('token'),
        tokenTypeHint: form.get('token_type_hint'),
      });
    }
  });

  await loginThroughOry(page, alice, '/my/plugins');
  const secondPage = await context.newPage();
  await secondPage.goto('/#/my/plugins');
  await expect(secondPage.getByRole('button', { name: '打开用户菜单' })).toBeVisible();

  const sessionBeforeRevoke = await page.evaluate(storedMarketSession);
  expect(sessionBeforeRevoke.accessToken).toBeTruthy();
  expect(sessionBeforeRevoke.refreshToken).toBeTruthy();
  expect(sessionBeforeRevoke.sessionSource).toBe('ory-hydra-pkce');
  expect(sessionBeforeRevoke.currentUser).toBeTruthy();
  await expect.poll(() => secondPage.evaluate(storedMarketSession)).toEqual(sessionBeforeRevoke);

  await page.getByRole('button', { name: '打开用户菜单' }).click();
  await page.getByRole('menuitem', { name: '取消授权' }).click();

  await expect(page).toHaveURL((url) => url.hash === '#/');
  await expect.poll(() => marketLogoutStatuses).toEqual([200]);
  await expect.poll(
    () => hydraRevocations
      .sort((left, right) => (left.tokenTypeHint ?? '').localeCompare(right.tokenTypeHint ?? '')),
    { message: 'Hydra should revoke exactly the Market access and refresh tokens' },
  ).toEqual([
    {
      status: 200,
      token: sessionBeforeRevoke.accessToken,
      tokenTypeHint: 'access_token',
    },
    {
      status: 200,
      token: sessionBeforeRevoke.refreshToken,
      tokenTypeHint: 'refresh_token',
    },
  ]);

  await expect.poll(() => page.evaluate(storedMarketSession)).toEqual(emptyMarketSession);
  await expect.poll(() => secondPage.evaluate(storedMarketSession)).toEqual(emptyMarketSession);
  await expect(secondPage.getByRole('button', { name: '打开用户菜单' })).toHaveCount(0);
  await expect(secondPage.getByRole('link', { name: '授权登录' })).toBeVisible();

  const kratosSessionResponse = await context.request.get(
    'http://127.0.0.1:4433/sessions/whoami',
    { timeout: 10_000 },
  );
  const kratosSessionBody = await kratosSessionResponse.text();
  expect(
    kratosSessionResponse.status(),
    `Market logout must preserve the Ory login session: ${kratosSessionBody}`,
  ).toBe(200);
  expect(JSON.parse(kratosSessionBody)).toMatchObject({
    active: true,
    identity: {
      id: expect.any(String),
      traits: { email: alice.email },
    },
  });
});
