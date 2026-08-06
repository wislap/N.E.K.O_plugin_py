import { expect, type Request, test } from '@playwright/test';

type MarketUser = {
  id: number;
  username: string;
  email: string;
};

type TokenResponse = {
  access_token?: string;
  refresh_token?: string;
  token_type?: string;
};

const MARKET_ORIGIN = 'http://127.0.0.1:5173';
const MARKET_API_URL = 'http://127.0.0.1:8000/api/v1';
const KRATOS_PUBLIC_URL = 'http://127.0.0.1:4433';
const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
};

function grantType(request: Request) {
  return new URLSearchParams(request.postData() ?? '').get('grant_type');
}

test.afterEach(async ({ context }) => {
  await context.unrouteAll({ behavior: 'ignoreErrors' });
});

test('OAuth login recovers when the browser loses a successful code exchange response', async ({ context, page }) => {
  test.setTimeout(90_000);
  let authorizationCodeRequestCount = 0;
  let authorizationCodeFailureCount = 0;
  let refreshGrantRequestCount = 0;
  let passwordSubmissionCount = 0;
  const authorizationCodeStatuses: number[] = [];

  let resolveFirstCommitted!: (token: TokenResponse) => void;
  let rejectFirstCommitted!: (error: unknown) => void;
  const firstCommittedPromise = new Promise<TokenResponse>((resolve, reject) => {
    resolveFirstCommitted = resolve;
    rejectFirstCommitted = reject;
  });
  let resolveSecondExchange!: () => void;
  const secondExchangePromise = new Promise<void>((resolve) => {
    resolveSecondExchange = resolve;
  });

  const countTokenRequest = (request: Request) => {
    if (request.method() !== 'POST' || new URL(request.url()).pathname !== '/oauth2/token') return;
    const currentGrantType = grantType(request);
    if (currentGrantType === 'authorization_code') authorizationCodeRequestCount += 1;
    if (currentGrantType === 'refresh_token') refreshGrantRequestCount += 1;
  };
  const countFailedTokenRequest = (request: Request) => {
    if (
      request.method() === 'POST'
      && new URL(request.url()).pathname === '/oauth2/token'
      && grantType(request) === 'authorization_code'
    ) {
      authorizationCodeFailureCount += 1;
    }
  };
  const countPasswordSubmission = (request: Request) => {
    if (request.method() !== 'POST') return;
    const body = request.postData() ?? '';
    if (body.includes('password=') || body.includes(encodeURIComponent(alice.password))) {
      passwordSubmissionCount += 1;
    }
  };
  page.on('request', countTokenRequest);
  page.on('requestfailed', countFailedTokenRequest);
  page.on('request', countPasswordSubmission);

  await context.route('**/oauth2/token', async (route) => {
    const currentGrantType = grantType(route.request());
    if (currentGrantType !== 'authorization_code') {
      await route.continue();
      return;
    }

    const ordinal = authorizationCodeStatuses.length + 1;
    try {
      const backendResponse = await route.fetch();
      const body = await backendResponse.text();
      authorizationCodeStatuses.push(backendResponse.status());
      if (ordinal === 1) {
        if (backendResponse.status() !== 200) {
          await route.fulfill({ response: backendResponse, body });
          rejectFirstCommitted(
            new Error(`real authorization_code exchange returned ${backendResponse.status()}`),
          );
          return;
        }
        const token = JSON.parse(body) as TokenResponse;
        await route.abort('connectionreset');
        resolveFirstCommitted(token);
        return;
      }

      await route.fulfill({ response: backendResponse, body });
      if (ordinal === 2) resolveSecondExchange();
    } catch (error) {
      if (ordinal === 1) rejectFirstCommitted(error);
      await route.abort('failed').catch(() => undefined);
      throw error;
    }
  });

  await page.goto('/#/login?next=%2Fupload');
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page
    .locator('input[name="identifier"], input[name="traits.email"], input[type="email"]')
    .first()
    .fill(alice.email);
  await page.locator('input[name="password"], input[type="password"]').first().fill(alice.password);
  await page.locator('form').first().locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname !== '/auth');
  if (new URL(page.url()).pathname === '/oauth2/consent') {
    await page.getByRole('button', { name: '确认授权' }).click();
  }

  const firstCommitted = await firstCommittedPromise;
  expect(firstCommitted.access_token).toBeTruthy();
  expect(firstCommitted.refresh_token).toBeTruthy();
  expect(firstCommitted.token_type?.toLowerCase()).toBe('bearer');
  await expect(page.getByRole('heading', { name: '授权失败' })).toBeVisible();
  await expect(page.getByRole('link', { name: '重新授权' })).toBeVisible();
  await expect(page.getByText('登录授权没有完成，请重新授权。')).toBeVisible();

  const sessionAfterLostResponse = await page.evaluate(() => ({
    accessToken: localStorage.getItem('token'),
    refreshToken: localStorage.getItem('refreshToken'),
    sessionSource: localStorage.getItem('oryAuthSessionSource'),
    currentUser: localStorage.getItem('currentUser'),
  }));
  expect(sessionAfterLostResponse).toEqual({
    accessToken: null,
    refreshToken: null,
    sessionSource: null,
    currentUser: null,
  });
  expect(authorizationCodeRequestCount).toBe(1);
  expect(authorizationCodeFailureCount).toBe(1);
  expect(refreshGrantRequestCount).toBe(0);
  expect(passwordSubmissionCount).toBe(1);

  const firstQuietSnapshot = {
    authorizationCodeRequestCount,
    authorizationCodeFailureCount,
    refreshGrantRequestCount,
    passwordSubmissionCount,
  };
  await new Promise((resolve) => setTimeout(resolve, 750));
  expect({
    authorizationCodeRequestCount,
    authorizationCodeFailureCount,
    refreshGrantRequestCount,
    passwordSubmissionCount,
  }).toEqual(firstQuietSnapshot);

  const kratosSessionResponse = await context.request.get(`${KRATOS_PUBLIC_URL}/sessions/whoami`);
  const kratosSessionBody = await kratosSessionResponse.text();
  expect(kratosSessionResponse.status(), kratosSessionBody).toBe(200);
  expect(JSON.parse(kratosSessionBody)).toMatchObject({
    active: true,
    identity: {
      traits: { email: alice.email },
    },
  });

  await page.getByRole('link', { name: '重新授权' }).click();
  await expect(page.getByRole('heading', { name: '授权 N.E.K.O. Market' })).toBeVisible();
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();

  const consentButton = page.getByRole('button', { name: '确认授权' });
  const nextStep = await Promise.race([
    consentButton.waitFor({ state: 'visible', timeout: 15_000 }).then(() => 'consent' as const),
    secondExchangePromise.then(() => 'exchange' as const),
  ]);
  if (nextStep === 'consent') {
    await consentButton.click();
    await secondExchangePromise;
  }

  await expect.poll(() => page.evaluate(() => localStorage.getItem('token')), {
    message: 'The explicit second authorization should store a fresh Market access token',
  }).toBeTruthy();
  await expect.poll(() => page.evaluate(() => localStorage.getItem('refreshToken'))).toBeTruthy();
  await expect.poll(() => page.evaluate(() => localStorage.getItem('oryAuthSessionSource')))
    .toBe('ory-hydra-pkce');

  const accessToken = await page.evaluate(() => localStorage.getItem('token'));
  expect(accessToken).toBeTruthy();
  const marketUserResponse = await context.request.get(`${MARKET_API_URL}/auth/me`, {
    headers: { authorization: `Bearer ${accessToken}` },
  });
  const marketUserBody = await marketUserResponse.text();
  expect(marketUserResponse.status(), marketUserBody).toBe(200);
  const marketUser = JSON.parse(marketUserBody) as MarketUser;
  expect(marketUser).toMatchObject({
    username: 'alice',
    email: alice.email,
  });
  expect(marketUser.id).toBeGreaterThan(0);

  await expect.poll(() => page.evaluate(() => {
    const value = localStorage.getItem('currentUser');
    return value ? JSON.parse(value) as MarketUser : null;
  })).toMatchObject({
    id: marketUser.id,
    username: marketUser.username,
    email: marketUser.email,
  });

  await new Promise((resolve) => setTimeout(resolve, 750));
  expect(authorizationCodeStatuses).toEqual([200, 200]);
  expect(authorizationCodeRequestCount).toBe(2);
  expect(authorizationCodeFailureCount).toBe(1);
  expect(refreshGrantRequestCount).toBe(0);
  expect(passwordSubmissionCount, 'The active Ory session must avoid a second credential login').toBe(1);

  const finalLocation = new URL(page.url());
  const originalNextWasLost = (
    finalLocation.origin === MARKET_ORIGIN
    && finalLocation.pathname === '/'
    && finalLocation.hash === '#/'
  );
  test.fail(
    originalNextWasLost,
    'Project-N-E-K-O/N.E.K.O-PluginMarket#63: OAuth recovery loses the original /upload continuation',
  );
  expect(finalLocation.origin).toBe(MARKET_ORIGIN);
  expect(finalLocation.pathname).toBe('/');
  expect(finalLocation.hash).toBe('#/upload');
});
