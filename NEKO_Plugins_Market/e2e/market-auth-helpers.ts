import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type Browser, type Page } from '@playwright/test';

export type LoginCredentials = {
  email: string;
  password: string;
};

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const AUTH_WEB_URL = process.env.E2E_AUTH_WEB_URL ?? 'http://127.0.0.1:4455';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

async function submitOryLogin(page: Page, credentials: LoginCredentials) {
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

export async function loginThroughOry(page: Page, credentials: LoginCredentials, next: string) {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', {
    name: /继续(?:登录|授权)|Continue to (?:log in|sign in|authorize)/i,
  }).click();
  await submitOryLogin(page, credentials);
  await expect(page).toHaveURL(new RegExp(`#${next.replace(/\//g, '\\/')}`));
  await expect.poll(() => page.evaluate(() => localStorage.getItem('token'))).toBeTruthy();
}

export async function marketToken(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('token'));
  expect(token, 'Market access token should exist after Ory login').toBeTruthy();
  return token as string;
}

export async function apiJson<T>(
  page: Page,
  method: 'GET' | 'POST',
  pathname: string,
  data?: Record<string, unknown>,
  expectedStatus = 200,
) {
  const response = await page.context().request.fetch(`${API_BASE_URL}${pathname}`, {
    method,
    headers: { authorization: `Bearer ${await marketToken(page)}` },
    data,
  });
  const body = await response.text();
  expect(response.status(), `${method} ${pathname}: ${body}`).toBe(expectedStatus);
  return JSON.parse(body) as T;
}

export async function ensurePluginAdminReviewer(
  browser: Browser,
  rootCredentials: LoginCredentials,
  reviewerCredentials: LoginCredentials,
) {
  const context = await browser.newContext();
  const page = await context.newPage();
  try {
    await loginThroughOry(page, rootCredentials, '/my/plugins');
    await page.goto(`${AUTH_WEB_URL}/admin/access?app=market&q=${encodeURIComponent(reviewerCredentials.email)}`);
    await expect(page.getByRole('heading', { name: '成员授权' })).toBeVisible();

    const reviewer = page.locator('.admin-access-member-candidates button').filter({
      hasText: reviewerCredentials.email,
    });
    await expect(reviewer).toHaveCount(1);
    await reviewer.click();
    await expect(page.locator('.admin-access-member-result')).toBeVisible();

    const assignedPluginAdmin = page
      .locator('.admin-access-member-result .admin-chip')
      .filter({ hasText: 'plugin_admin' });
    if (await assignedPluginAdmin.count() === 0) {
      await page.getByLabel('选择角色').selectOption('plugin_admin');
      await page.getByRole('button', { name: '授予角色' }).click();
      await expect(assignedPluginAdmin).toHaveCount(1);
    }
  } finally {
    await context.close();
  }
}

export function runOneReviewJob(workerIdPrefix: string) {
  try {
    execFileSync(
      'uv',
      [
        'run',
        'python',
        'scripts/run_review_worker.py',
        '--once',
        '--worker-id',
        `${workerIdPrefix}-${randomUUID()}`,
      ],
      {
        cwd: marketRoot,
        env: {
          ...process.env,
          ENVIRONMENT: 'development',
          REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS: '1',
          REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS: '0',
        },
        encoding: 'utf8',
        stdio: 'pipe',
        timeout: 60_000,
        killSignal: 'SIGTERM',
      },
    );
  } catch (error) {
    const workerError = error as Error & {
      stdout?: string | Buffer;
      stderr?: string | Buffer;
      signal?: string;
    };
    throw new Error([
      `Review worker failed or exceeded 60s${workerError.signal ? ` (${workerError.signal})` : ''}: ${workerError.message}`,
      `stdout:\n${workerError.stdout?.toString().trim() || '<empty>'}`,
      `stderr:\n${workerError.stderr?.toString().trim() || '<empty>'}`,
    ].join('\n'));
  }
}
