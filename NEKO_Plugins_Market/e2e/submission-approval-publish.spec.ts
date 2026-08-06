import { execFileSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type Browser, type Page, test } from '@playwright/test';

type EmailLoginCredentials = {
  email: string;
  password: string;
};

type RepositoryPreview = {
  resolved_commit: string;
  submitted_ref: string;
  commit_url: string;
  plugin_id: string | null;
  plugin_name: string | null;
  description: string | null;
  short_description: string | null;
  license_name: string | null;
  workflow_status: 'available' | 'missing' | 'disabled' | 'unknown';
};

type SubmissionSnapshot = {
  id: number;
  plugin_name: string;
  plugin_slug: string;
  resolved_commit: string | null;
};

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
  current_snapshot: SubmissionSnapshot | null;
};

type ReviewApprovalGate = {
  status: 'waiting' | 'ready' | 'blocked' | 'attention';
  can_approve: boolean;
  override_allowed: boolean;
  checks: Array<{
    check_id: string;
    execution_state: 'idle' | 'queued' | 'running';
    conclusion: 'passed' | 'failed' | 'error' | 'waived' | 'stale' | null;
    diagnostic_code: string | null;
  }>;
  blockers: Array<{ code: string; message: string }>;
  warnings: Array<{ code: string; message: string }>;
};

type PublicPlugin = {
  id: number;
  name: string;
  slug: string;
  status: string;
  download_count: number;
  latest_version: {
    version: string;
    channel: string;
    package_url: string;
    package_sha256: string;
  } | null;
};

type PublishedVersion = {
  id: number;
  plugin_id: number;
  version: string;
  channel: string;
  is_latest: boolean;
  package_url: string;
  package_sha256: string;
  verification_status: string;
};

const loginCredentials = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, EmailLoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const AUTH_WEB_URL = process.env.E2E_AUTH_WEB_URL ?? 'http://127.0.0.1:4455';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const repositoryUrl = 'https://github.com/StarrySerendipity/n.e.k.o_plugin_codex_adapter';
const releaseUrl = `${repositoryUrl}/releases/tag/v0.1.0`;
const submissionCommit = '70c582b91f4eb03f9cee4c393d3393e97f7b79a6';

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

async function loginThroughOry(page: Page, credentials: EmailLoginCredentials, next: string) {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await submitOryLogin(page, credentials);
  await expect(page).toHaveURL(new RegExp(`#${next.replace(/\//g, '\\/')}`));
  await expect.poll(() => page.evaluate(() => localStorage.getItem('token'))).toBeTruthy();
}

async function marketToken(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('token'));
  expect(token, 'Market access token should exist after Ory login').toBeTruthy();
  return token as string;
}

async function apiJson<T>(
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

async function postWithBoundedGitHubRetry<T>(
  page: Page,
  pathname: string,
  data: Record<string, unknown>,
) {
  let lastStatus = 0;
  let lastBody = '';
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    const response = await page.context().request.post(`${API_BASE_URL}${pathname}`, {
      headers: { authorization: `Bearer ${await marketToken(page)}` },
      data,
    });
    lastStatus = response.status();
    lastBody = await response.text();
    if (lastStatus === 200) return JSON.parse(lastBody) as T;
    if (lastStatus !== 400 || !lastBody.includes('GitHub commit 解析暂时失败')) break;
    test.info().annotations.push({
      type: 'github-network-retry',
      description: `${pathname} attempt ${attempt} hit a transient GitHub commit resolution failure`,
    });
    if (attempt < 3) await new Promise((resolve) => setTimeout(resolve, attempt * 500));
  }
  expect(lastStatus, `POST ${pathname}: ${lastBody}`).toBe(200);
  throw new Error('unreachable');
}

async function ensureReviewerRole(browser: Browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  try {
    await loginThroughOry(page, loginCredentials.root, '/my/plugins');
    await page.goto(`${AUTH_WEB_URL}/admin/access?app=market&q=${encodeURIComponent(loginCredentials.reviewer.email)}`);
    await expect(page.getByRole('heading', { name: '成员授权' })).toBeVisible();

    const reviewer = page.locator('.admin-access-member-candidates button').filter({
      hasText: loginCredentials.reviewer.email,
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

function runOneReviewJob() {
  execFileSync(
    'uv',
    [
      'run',
      'python',
      'scripts/run_review_worker.py',
      '--once',
      '--worker-id',
      `playwright-golden-path-${randomUUID()}`,
    ],
    {
      cwd: marketRoot,
      env: {
        ...process.env,
        ENVIRONMENT: 'development',
        // Keep workflow discovery bounded in E2E. If this immutable commit gains
        // a repository workflow later, the worker still reaches the documented
        // manual-review degradation state in one pass.
        REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS: '1',
        REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS: '0',
      },
      encoding: 'utf8',
      stdio: 'pipe',
    },
  );
}

test('author submission can be legally approved, published, and downloaded publicly', async ({ browser, page, request }) => {
  test.setTimeout(120_000);
  const pluginName = `Codex Adapter E2E ${Date.now().toString(36)}`;

  await loginThroughOry(page, loginCredentials.alice, '/upload');
  const preview = await postWithBoundedGitHubRetry<RepositoryPreview>(
    page,
    '/review/submissions/repository-preview',
    { repo_url: repositoryUrl, submitted_ref: submissionCommit },
  );
  expect(preview).toMatchObject({
    plugin_id: 'codex_adapter',
    resolved_commit: submissionCommit,
  });

  const draft = await apiJson<Submission>(
    page,
    'POST',
    '/review/submissions/drafts',
    {
      repo_url: repositoryUrl,
      plugin_name: pluginName,
      plugin_slug: preview.plugin_id,
      description: preview.description,
      short_description: preview.short_description,
      zone_slug: 'function',
      tags: ['E2E'],
      submitted_ref: preview.submitted_ref,
      resolved_commit: preview.resolved_commit,
      commit_url: preview.commit_url,
      license_name: preview.license_name,
      metadata: { source: 'approval_publish_e2e' },
    },
    201,
  );
  expect(draft.status).toBe('draft');

  const submitted = await postWithBoundedGitHubRetry<Submission>(
    page,
    `/review/submissions/${draft.id}/submit`,
    { note: 'E2E golden-path submission' },
  );
  expect(submitted).toMatchObject({ status: 'submitted', decision: null });
  expect(submitted.current_snapshot_id).toBeTruthy();

  await page.goto(`/#/my/plugins?submission=${submitted.id}`);
  await expect(page.getByRole('dialog', { name: pluginName })).toBeVisible();
  await expect(page.getByText(`申请 #${submitted.id} · Revision 1`)).toBeVisible();

  await ensureReviewerRole(browser);
  const reviewerContext = await browser.newContext();
  const reviewerPage = await reviewerContext.newPage();
  try {
    await loginThroughOry(reviewerPage, loginCredentials.reviewer, '/admin');
    const started = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/start`,
      { note: 'Start the E2E golden-path review' },
    );
    expect(started).toMatchObject({ status: 'in_review', decision: null });
    expect(started.current_review_case_id).toBeTruthy();

    await apiJson(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/snapshots/${submitted.current_snapshot_id}/checks/plugin.verify/jobs`,
      undefined,
      202,
    );

    const queuedGate = await apiJson<ReviewApprovalGate>(
      reviewerPage,
      'GET',
      `/admin/review/submissions/${submitted.id}/approval-gate`,
    );
    expect(queuedGate).toMatchObject({ status: 'waiting', can_approve: false });

    runOneReviewJob();

    const gate = await apiJson<ReviewApprovalGate>(
      reviewerPage,
      'GET',
      `/admin/review/submissions/${submitted.id}/approval-gate`,
    );
    expect(gate).toMatchObject({
      status: 'ready',
      can_approve: true,
      override_allowed: false,
      blockers: [],
    });
    const verificationCheck = gate.checks.find(({ check_id: checkId }) => checkId === 'plugin.verify');
    expect(verificationCheck).toMatchObject({
      check_id: 'plugin.verify',
      execution_state: 'idle',
    });
    expect(['workflow_missing', 'workflow_disabled', 'workflow_not_run'])
      .toContain(verificationCheck?.diagnostic_code);
    expect(gate.warnings).toContainEqual(expect.objectContaining({
      code: 'verification_degraded:plugin.verify',
    }));

    const approved = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/cases/${started.current_review_case_id}/approve`,
      {
        summary: 'Manual review completed after deterministic workflow availability check.',
        force: false,
      },
    );
    expect(approved).toMatchObject({
      id: submitted.id,
      status: 'closed',
      decision: 'approved',
    });
    expect(approved.plugin_id).toBeTruthy();

    const publicBeforeRelease = await request.get(`${API_BASE_URL}/plugins/${approved.plugin_id}`);
    expect(publicBeforeRelease.status()).toBe(200);
    expect((await publicBeforeRelease.json() as PublicPlugin).latest_version).toBeNull();

    const published = await apiJson<PublishedVersion>(
      page,
      'POST',
      `/plugins/${approved.plugin_id}/versions/publish-from-release`,
      {
        release_url: releaseUrl,
        channel: 'stable',
        changelog: 'E2E golden-path release',
      },
      201,
    );
    expect(published).toMatchObject({
      plugin_id: approved.plugin_id,
      version: '0.1.0',
      channel: 'stable',
      is_latest: true,
      verification_status: 'unverified',
    });
    expect(published.package_url).toMatch(/\/codex_adapter\.neko-plugin$/);
    expect(published.package_sha256).toMatch(/^[0-9a-f]{64}$/);

    const publicDetail = await request.get(`${API_BASE_URL}/plugins/${approved.plugin_id}`);
    expect(publicDetail.status()).toBe(200);
    const publicPlugin = await publicDetail.json() as PublicPlugin;
    expect(publicPlugin).toMatchObject({
      id: approved.plugin_id,
      name: pluginName,
      slug: 'codex_adapter',
      latest_version: {
        version: '0.1.0',
        channel: 'stable',
        package_url: published.package_url,
        package_sha256: published.package_sha256,
      },
    });

    const packageResponse = await request.get(published.package_url, { timeout: 60_000 });
    expect(packageResponse.status()).toBe(200);
    const packageBytes = await packageResponse.body();
    expect(packageBytes.length).toBeGreaterThan(0);
    expect(createHash('sha256').update(packageBytes).digest('hex')).toBe(published.package_sha256);

    const publicContext = await browser.newContext();
    const publicPage = await publicContext.newPage();
    try {
      await publicPage.goto(`/#/plugin/${approved.plugin_id}`);
      await expect(publicPage.getByRole('heading', { name: pluginName }).first()).toBeVisible();
      const installButton = publicPage.getByRole('button', { name: /^(安装插件|安装到 N\.E\.K\.O)$/ });
      await expect(installButton).toBeEnabled();

      const beforeDownloads = publicPlugin.download_count;
      const recordResponsePromise = publicPage.waitForResponse((response) => (
        response.request().method() === 'POST'
        && new URL(response.url()).pathname === `/api/v1/plugins/${approved.plugin_id}/download`
      ));
      await installButton.click();
      expect((await recordResponsePromise).status()).toBe(200);

      await expect.poll(async () => {
        const response = await request.get(`${API_BASE_URL}/plugins/${approved.plugin_id}`);
        return (await response.json() as PublicPlugin).download_count;
      }).toBe(beforeDownloads + 1);
    } finally {
      await publicContext.close();
    }
  } finally {
    await reviewerContext.close();
  }
});
