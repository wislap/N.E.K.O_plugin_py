import { expect, type Page, type Request, test } from '@playwright/test';

import {
  type LoginCredentials,
  loginThroughOry,
  marketToken,
} from './market-auth-helpers';

type StoredMarketSession = {
  accessToken: string | null;
  refreshToken: string | null;
  sessionSource: string | null;
  currentUser: string | null;
};

type Submission = {
  id: number;
  status: string;
  decision: string | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
};

type SubmissionPage = {
  items: Submission[];
};

type MarketUser = {
  id: number;
  username: string;
  email: string;
};

type ObservedGrantType = 'authorization_code' | 'refresh_token';

type TokenGrantLedger = {
  requests: number;
  responses: number[];
  requestFailed: number;
  requestFinished: number;
  pending: Set<Request>;
};

const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
} satisfies LoginCredentials;

const MARKET_API_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const KRATOS_PUBLIC_URL = process.env.E2E_KRATOS_PUBLIC_URL ?? 'http://127.0.0.1:4433';
const LOGIN_DESTINATION = '#/login?next=%2Fmy%2Fplugins';

function grantType(request: Request) {
  return new URLSearchParams(request.postData() ?? '').get('grant_type');
}

function observedGrantType(request: Request): ObservedGrantType | null {
  if (
    request.method() !== 'POST'
    || new URL(request.url()).pathname !== '/oauth2/token'
  ) {
    return null;
  }
  const value = grantType(request);
  return value === 'authorization_code' || value === 'refresh_token' ? value : null;
}

function newTokenGrantLedger(): TokenGrantLedger {
  return {
    requests: 0,
    responses: [],
    requestFailed: 0,
    requestFinished: 0,
    pending: new Set(),
  };
}

function tokenGrantSnapshot(ledger: TokenGrantLedger) {
  return {
    requests: ledger.requests,
    responses: [...ledger.responses],
    requestFailed: ledger.requestFailed,
    requestFinished: ledger.requestFinished,
    pending: ledger.pending.size,
  };
}

function storedMarketSession() {
  return {
    accessToken: localStorage.getItem('token'),
    refreshToken: localStorage.getItem('refreshToken'),
    sessionSource: localStorage.getItem('oryAuthSessionSource'),
    currentUser: localStorage.getItem('currentUser'),
  } satisfies StoredMarketSession;
}

function submissionState(page: SubmissionPage) {
  return page.items.map((item) => ({
    id: item.id,
    status: item.status,
    decision: item.decision,
    pluginId: item.plugin_id,
    snapshotId: item.current_snapshot_id,
    caseId: item.current_review_case_id,
  })).sort((left, right) => left.id - right.id);
}

async function getMine(page: Page, accessToken: string) {
  const response = await page.context().request.get(`${MARKET_API_URL}/review/submissions/mine`, {
    headers: { authorization: `Bearer ${accessToken}` },
    timeout: 10_000,
  });
  const body = await response.text();
  expect(response.status(), body).toBe(200);
  return JSON.parse(body) as SubmissionPage;
}

test('a rejected refresh on My Plugins returns to login and recovers through the live Ory session', async ({ page }) => {
  test.setTimeout(90_000);
  let passwordSubmissionCount = 0;
  let mineRequestCount = 0;
  let mineRequestFailureCount = 0;
  const mineStatuses: number[] = [];
  const tokenLedger = {
    authorization_code: newTokenGrantLedger(),
    refresh_token: newTokenGrantLedger(),
  } satisfies Record<ObservedGrantType, TokenGrantLedger>;
  const observedTokenRequests = new Map<Request, ObservedGrantType>();

  page.on('request', (request) => {
    const body = request.postData() ?? '';
    if (
      request.method() === 'POST'
      && (body.includes('password=') || body.includes(encodeURIComponent(alice.password)))
    ) {
      passwordSubmissionCount += 1;
    }
    const currentGrant = observedGrantType(request);
    if (currentGrant) {
      tokenLedger[currentGrant].requests += 1;
      tokenLedger[currentGrant].pending.add(request);
      observedTokenRequests.set(request, currentGrant);
    }
  });
  page.on('response', (response) => {
    const currentGrant = observedTokenRequests.get(response.request());
    if (currentGrant) tokenLedger[currentGrant].responses.push(response.status());
  });
  page.on('requestfailed', (request) => {
    const currentGrant = observedTokenRequests.get(request);
    if (currentGrant) {
      tokenLedger[currentGrant].requestFailed += 1;
      tokenLedger[currentGrant].pending.delete(request);
    }
  });
  page.on('requestfinished', (request) => {
    const currentGrant = observedTokenRequests.get(request);
    if (currentGrant) {
      tokenLedger[currentGrant].requestFinished += 1;
      tokenLedger[currentGrant].pending.delete(request);
    }
  });

  await loginThroughOry(page, alice, '/my/plugins');
  await expect(page.getByRole('heading', { name: '我的插件申请' })).toBeVisible();
  expect(passwordSubmissionCount).toBe(1);
  await expect.poll(() => tokenGrantSnapshot(tokenLedger.authorization_code)).toEqual({
    requests: 1,
    responses: [200],
    requestFailed: 0,
    requestFinished: 1,
    pending: 0,
  });
  expect(tokenGrantSnapshot(tokenLedger.refresh_token)).toEqual({
    requests: 0,
    responses: [],
    requestFailed: 0,
    requestFinished: 0,
    pending: 0,
  });
  const initialToken = await marketToken(page);
  const mineBefore = submissionState(await getMine(page, initialToken));

  const initialKratosSession = await page.context().request.get(`${KRATOS_PUBLIC_URL}/sessions/whoami`);
  const initialKratosBody = await initialKratosSession.text();
  expect(initialKratosSession.status(), initialKratosBody).toBe(200);
  expect(JSON.parse(initialKratosBody)).toMatchObject({
    active: true,
    identity: { traits: { email: alice.email } },
  });

  page.on('request', (request) => {
    if (
      request.method() === 'GET'
      && new URL(request.url()).pathname === '/api/v1/review/submissions/mine'
    ) {
      mineRequestCount += 1;
    }
  });
  page.on('requestfailed', (request) => {
    if (
      request.method() === 'GET'
      && new URL(request.url()).pathname === '/api/v1/review/submissions/mine'
    ) {
      mineRequestFailureCount += 1;
    }
  });
  page.on('response', (response) => {
    const request = response.request();
    const pathname = new URL(response.url()).pathname;
    if (
      request.method() === 'GET'
      && pathname === '/api/v1/review/submissions/mine'
    ) {
      mineStatuses.push(response.status());
    }
  });

  await page.evaluate(() => {
    localStorage.setItem('token', 'expired-access-token-for-my-plugins-recovery-e2e');
    localStorage.setItem('refreshToken', 'invalid-refresh-token-for-my-plugins-recovery-e2e');
  });
  await page.reload({ waitUntil: 'domcontentloaded' });

  await expect.poll(() => tokenGrantSnapshot(tokenLedger.refresh_token), {
    message: 'Hydra must reject exactly one real refresh grant',
  }).toEqual({
    requests: 1,
    responses: [400],
    requestFailed: 0,
    requestFinished: 1,
    pending: 0,
  });
  await expect.poll(() => page.evaluate(storedMarketSession)).toEqual({
    accessToken: null,
    refreshToken: null,
    sessionSource: null,
    currentUser: null,
  });
  await page.waitForTimeout(750);
  expect(mineRequestCount).toBe(1);
  expect(mineRequestFailureCount).toBe(0);
  expect(mineStatuses).toEqual([401]);
  expect(tokenGrantSnapshot(tokenLedger.refresh_token)).toEqual({
    requests: 1,
    responses: [400],
    requestFailed: 0,
    requestFinished: 1,
    pending: 0,
  });
  expect(tokenGrantSnapshot(tokenLedger.authorization_code)).toEqual({
    requests: 1,
    responses: [200],
    requestFailed: 0,
    requestFinished: 1,
    pending: 0,
  });

  const kratosAfterRefreshRejection = await page.context().request.get(
    `${KRATOS_PUBLIC_URL}/sessions/whoami`,
  );
  const kratosAfterRefreshBody = await kratosAfterRefreshRejection.text();
  expect(kratosAfterRefreshRejection.status(), kratosAfterRefreshBody).toBe(200);
  expect(JSON.parse(kratosAfterRefreshBody)).toMatchObject({
    active: true,
    identity: { traits: { email: alice.email } },
  });

  const loginLink = page.getByRole('link', { name: '授权登录' });
  await expect(loginLink).toHaveAttribute('href', LOGIN_DESTINATION);
  const protectedHeading = page.getByRole('heading', { name: '我的插件申请' });
  const knownProtectedRouteLeak = (
    new URL(page.url()).hash === '#/my/plugins'
    && await protectedHeading.isVisible()
    && await page.getByText('无法验证 Ory 凭据', { exact: true }).isVisible()
    && await loginLink.isVisible()
  );
  if (knownProtectedRouteLeak) {
    // Continue through the same public login destination so the remaining SSO
    // recovery contract is still exercised while #69 remains open.
    await loginLink.click();
  }
  await expect(page).toHaveURL((url) => url.hash === LOGIN_DESTINATION);
  await expect(page.getByRole('heading', { name: '授权 N.E.K.O. Market' })).toBeVisible();
  await expect(protectedHeading).toHaveCount(0);

  const authorizationCodeResponse = page.waitForResponse((response) => (
    response.status() === 200
    && response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/oauth2/token'
    && grantType(response.request()) === 'authorization_code'
  ));
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  const consentButton = page.getByRole('button', { name: '确认授权' });
  const nextOryStep = await Promise.race([
    consentButton.waitFor({ state: 'visible', timeout: 15_000 }).then(() => 'consent' as const),
    authorizationCodeResponse.then(() => 'exchange' as const),
  ]);
  if (nextOryStep === 'consent') await consentButton.click();
  await authorizationCodeResponse;

  await expect(page).toHaveURL((url) => url.hash === '#/my/plugins');
  await expect(page.getByRole('heading', { name: '我的插件申请' })).toBeVisible();
  await expect(page.getByRole('button', { name: '打开用户菜单' })).toBeVisible();
  await expect.poll(() => page.evaluate(storedMarketSession)).toMatchObject({
    accessToken: expect.any(String),
    refreshToken: expect.any(String),
    sessionSource: 'ory-hydra-pkce',
    currentUser: expect.any(String),
  });

  const recoveredToken = await marketToken(page);
  expect(recoveredToken).not.toBe(initialToken);
  const recoveredUserResponse = await page.context().request.get(`${MARKET_API_URL}/auth/me`, {
    headers: { authorization: `Bearer ${recoveredToken}` },
  });
  const recoveredUserBody = await recoveredUserResponse.text();
  expect(recoveredUserResponse.status(), recoveredUserBody).toBe(200);
  expect(JSON.parse(recoveredUserBody) as MarketUser).toMatchObject({
    username: 'alice',
    email: alice.email,
  });
  expect(submissionState(await getMine(page, recoveredToken))).toEqual(mineBefore);

  await page.waitForTimeout(750);
  expect(passwordSubmissionCount, 'The live Kratos session must avoid a second credential login').toBe(1);
  expect(mineRequestCount).toBe(2);
  expect(mineRequestFailureCount).toBe(0);
  expect(mineStatuses).toEqual([401, 200]);
  expect(tokenGrantSnapshot(tokenLedger.refresh_token)).toEqual({
    requests: 1,
    responses: [400],
    requestFailed: 0,
    requestFinished: 1,
    pending: 0,
  });
  expect(tokenGrantSnapshot(tokenLedger.authorization_code)).toEqual({
    requests: 2,
    responses: [200, 200],
    requestFailed: 0,
    requestFinished: 2,
    pending: 0,
  });
  test.fail(
    knownProtectedRouteLeak,
    'Project-N-E-K-O/N.E.K.O-PluginMarket#69: rejected refresh leaves My Plugins mounted after the Market session is cleared',
  );
  expect(
    knownProtectedRouteLeak,
    'A cleared Market session must not leave the protected My Plugins page mounted',
  ).toBe(false);
});
