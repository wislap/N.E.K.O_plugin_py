import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type Browser, type Page, test } from '@playwright/test';

type DemoAccount = {
  email: string;
  password: string;
};

type CurrentUserProjection = {
  id: number;
  username: string;
  email: string;
  display_name: string | null;
  email_verified: boolean;
  permissions: string[];
};

type SubmissionSnapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  repo_owner: string | null;
  repo_name: string | null;
  plugin_name: string;
  plugin_slug: string;
  description: string | null;
  zone_slug: string | null;
  tags: string[];
  metadata: Record<string, unknown>;
};

type Submission = {
  id: number;
  author_id: number;
  author_name: string | null;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  decision: string | null;
  current_snapshot_id: number | null;
  submitted_at: string | null;
  current_snapshot: SubmissionSnapshot | null;
};

type Paginated<T> = {
  items: T[];
  total: number;
};

type E2EResponse = {
  status(): number;
  text(): Promise<string>;
};

type PersistedSubmission = {
  id: number;
  status: string;
  decision: string | null;
  submitted_at: string | null;
  author_id: number;
  username: string;
  snapshot_id: number;
  revision_number: number;
  repo_url: string;
  repo_owner: string | null;
  repo_name: string | null;
  plugin_name: string;
  plugin_slug: string;
  description: string | null;
  zone_slug: string | null;
  tags: string;
  metadata: string;
};

const accounts = {
  alice: {
    email: 'alice@neko-demo.com',
    password: 'password123',
  },
  reviewer: {
    email: 'reviewer@neko-demo.com',
    password: 'password123',
  },
  root: {
    email: 'root@example.com',
    password: 'password',
  },
} satisfies Record<string, DemoAccount>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://localhost:8000/api/v1';
const AUTH_WEB_URL = process.env.E2E_AUTH_WEB_URL ?? 'http://127.0.0.1:4455';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');

async function submitOryLogin(page: Page, account: DemoAccount) {
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page
    .locator('input[name="identifier"], input[name="traits.email"], input[type="email"]')
    .first()
    .fill(account.email);
  await page
    .locator('input[name="password"], input[type="password"]')
    .first()
    .fill(account.password);
  await page.locator('form').first().locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname !== '/auth');
  if (new URL(page.url()).pathname === '/oauth2/consent') {
    await page.getByRole('button', { name: '确认授权' }).click();
  }
}

async function loginThroughOry(page: Page, account: DemoAccount, next: string) {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await submitOryLogin(page, account);
  await expect(page).toHaveURL(new RegExp(`#${next.replace(/\//g, '\\/')}`));
  await expect.poll(
    () => page.evaluate(() => localStorage.getItem('token')),
    { message: 'Ory callback should store the Market access token' },
  ).toBeTruthy();
}

async function marketToken(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('token'));
  expect(token, 'Market access token should exist after Ory login').toBeTruthy();
  return token as string;
}

async function getMarketJson<T>(page: Page, pathname: string) {
  const response = await page.context().request.get(`${API_BASE_URL}${pathname}`, {
    headers: { authorization: `Bearer ${await marketToken(page)}` },
  });
  expect(response.status(), `GET ${pathname} should succeed`).toBe(200);
  return response.json() as Promise<T>;
}

async function submitWithBoundedGitHubRetry(
  page: Page,
  submissionId: number,
  initialResponse: E2EResponse,
) {
  let response = initialResponse;
  let retried = false;
  for (let attempt = 1; attempt <= 2 && response.status() !== 200; attempt += 1) {
    const body = await response.text();
    if (response.status() !== 400 || !body.includes('GitHub commit 解析暂时失败')) {
      break;
    }
    retried = true;
    test.info().annotations.push({
      type: 'github-network-retry',
      description: `submit attempt ${attempt} hit a transient GitHub resolution failure`,
    });
    await new Promise((resolve) => setTimeout(resolve, attempt * 500));
    response = await page.context().request.post(
      `${API_BASE_URL}/review/submissions/${submissionId}/submit`,
      {
        headers: { authorization: `Bearer ${await marketToken(page)}` },
        data: { note: 'Retry the same draft after a transient GitHub resolution failure.' },
      },
    );
  }
  return { response, retried };
}

async function ensureReviewerRole(browser: Browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  try {
    await loginThroughOry(page, accounts.root, '/my/plugins');
    await page.goto(`${AUTH_WEB_URL}/admin/access?app=market&q=${encodeURIComponent(accounts.reviewer.email)}`);
    await expect(page.getByRole('heading', { name: '成员授权' })).toBeVisible();

    const reviewer = page.locator('.admin-access-member-candidates button').filter({
      hasText: accounts.reviewer.email,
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

function readPersistedSubmission(submissionId: number) {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const row = database.prepare(`
      SELECT
        submission.id,
        submission.status,
        submission.decision,
        submission.submitted_at,
        submission.author_id,
        author.username,
        snapshot.id AS snapshot_id,
        snapshot.revision_number,
        snapshot.repo_url,
        snapshot.repo_owner,
        snapshot.repo_name,
        snapshot.plugin_name,
        snapshot.plugin_slug,
        snapshot.description,
        snapshot.zone_slug,
        snapshot.tags,
        snapshot.metadata
      FROM plugin_submissions AS submission
      JOIN users AS author ON author.id = submission.author_id
      JOIN plugin_submission_snapshots AS snapshot
        ON snapshot.id = submission.current_snapshot_id
      WHERE submission.id = ?
    `).get(submissionId) as PersistedSubmission | undefined;
    const events = database.prepare(`
      SELECT event_type
      FROM plugin_review_events
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as Array<{ event_type: string }>;
    return { row, events };
  } finally {
    database.close();
  }
}

test('Ory login persists a plugin upload for both author and reviewer', async ({ browser, page }) => {
  const uniqueId = `${Date.now().toString(36)}_${randomUUID().replaceAll('-', '').slice(0, 10)}`;
  // Submission validates the target against GitHub, so use the maintained
  // public fixture repository while keeping all authored metadata unique.
  const repositoryName = 'n.e.k.o_plugin_lifekit';
  const repositoryUrl = `https://github.com/wislap/${repositoryName}`;
  const pluginName = `E2E Full Flow ${uniqueId}`;
  const description = `Persistent Ory upload flow ${uniqueId}`;

  await test.step('login through Ory and verify the persisted Market user projection', async () => {
    await loginThroughOry(page, accounts.alice, '/upload');

    const currentUser = await getMarketJson<CurrentUserProjection>(page, '/auth/me');
    expect(currentUser).toMatchObject({
      username: 'alice',
      email: accounts.alice.email,
      // Display-name personalization belongs to Community and is absent in
      // this Auth + Market E2E topology.
      display_name: null,
      email_verified: true,
    });
    expect(currentUser.id).toBeGreaterThan(0);

    await expect.poll(
      () => page.evaluate(() => {
        const user = JSON.parse(localStorage.getItem('currentUser') ?? '{}') as {
          id?: number;
          username?: string;
          email?: string;
        };
        return `${user.id ?? ''}|${user.username ?? ''}|${user.email ?? ''}`;
      }),
      { message: 'The browser cache should contain the same Market user projection' },
    ).toBe(`${currentUser.id}|alice|${accounts.alice.email}`);
  });

  let submitted!: Submission;
  await test.step('fill the upload UI and observe both real write requests', async () => {
    await page.getByLabel('仓库 URL').fill(repositoryUrl);
    await page.getByLabel('插件名称').fill(pluginName);
    await page.getByLabel('简介').fill(description);
    await page.getByRole('combobox').click();
    await page.getByRole('option', { name: '功能区' }).click();
    await page.getByRole('button', { name: '工具', exact: true }).click();

    const previewResponsePromise = page.waitForResponse((response) =>
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === '/api/v1/review/submissions/repository-preview',
    );
    await page.getByRole('button', { name: '读取仓库信息' }).click();
    const previewResponse = await previewResponsePromise;
    expect(previewResponse.status()).toBe(200);
    const preview = await previewResponse.json() as {
      resolved_commit: string;
      submitted_ref: string;
      commit_url: string;
    };
    expect(preview.resolved_commit).toMatch(/^[0-9a-f]{40}$/);
    expect(preview.submitted_ref).toBeTruthy();
    expect(preview.commit_url).toContain(`/wislap/${repositoryName}/commit/`);
    await expect(page.getByText('仓库信息已读取')).toBeVisible();

    const draftResponsePromise = page.waitForResponse((response) =>
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === '/api/v1/review/submissions/drafts',
    );
    const submitResponsePromise = page.waitForResponse((response) =>
      response.request().method() === 'POST'
      && /\/api\/v1\/review\/submissions\/\d+\/submit$/.test(new URL(response.url()).pathname),
    );
    await page.getByRole('button', { name: '提交审核申请' }).click();

    const draftResponse = await draftResponsePromise;
    expect(draftResponse.status()).toBe(201);
    const draft = await draftResponse.json() as Submission;
    expect(draft.status).toBe('draft');
    expect(draft.current_snapshot).toMatchObject({
      repo_url: repositoryUrl,
      plugin_name: pluginName,
      plugin_slug: 'lifekit',
      zone_slug: 'function',
      tags: ['工具'],
      metadata: { source: 'web_upload' },
    });

    const initialSubmitResponse = await submitResponsePromise;
    const submitResult = await submitWithBoundedGitHubRetry(
      page,
      draft.id,
      initialSubmitResponse,
    );
    const submitBody = await submitResult.response.text();
    expect(
      submitResult.response.status(),
      `submit should succeed after bounded transient retries: ${submitBody}`,
    ).toBe(200);
    submitted = JSON.parse(submitBody) as Submission;
    expect(submitted).toMatchObject({
      id: draft.id,
      author_id: draft.author_id,
      status: 'submitted',
      decision: null,
      current_snapshot_id: draft.current_snapshot_id,
    });
    expect(submitted.submitted_at).toBeTruthy();
    expect(submitted.current_snapshot).toMatchObject({
      id: draft.current_snapshot_id,
      revision_number: 1,
      repo_url: repositoryUrl,
      repo_owner: 'wislap',
      repo_name: repositoryName,
      plugin_name: pluginName,
      plugin_slug: 'lifekit',
      description,
      zone_slug: 'function',
      tags: ['工具'],
      metadata: { source: 'web_upload' },
    });
    if (submitResult.retried) {
      await page.goto(`/#/my/plugins?submission=${submitted.id}`);
    }
  });

  await test.step('show that exact persisted submission in the author UI and API', async () => {
    await expect(page).toHaveURL(new RegExp(`/my/plugins\\?submission=${submitted.id}$`));
    const detailDialog = page.getByRole('dialog', { name: pluginName });
    await expect(detailDialog).toBeVisible();
    await expect(detailDialog.getByText(`申请 #${submitted.id} · Revision 1`)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(detailDialog).toBeHidden();
    await expect(page.getByRole('heading', { name: '我的插件申请' })).toBeVisible();
    const authorCard = page.locator('article').filter({ hasText: pluginName });
    await expect(authorCard).toHaveCount(1);
    await expect(authorCard.getByRole('heading', { name: pluginName })).toBeVisible();
    await expect(authorCard.getByText(`申请 #${submitted.id}`)).toBeVisible();
    await expect(authorCard.getByText('刚刚提交')).toBeVisible();

    const mine = await getMarketJson<Paginated<Submission>>(
      page,
      `/review/submissions/mine?q=${encodeURIComponent(pluginName)}&page_size=100`,
    );
    expect(mine.items).toHaveLength(1);
    expect(mine.items[0]).toMatchObject({
      id: submitted.id,
      author_id: submitted.author_id,
      status: 'submitted',
      decision: null,
      current_snapshot_id: submitted.current_snapshot_id,
      current_snapshot: {
        repo_url: repositoryUrl,
        plugin_name: pluginName,
        plugin_slug: 'lifekit',
      },
    });
  });

  await test.step('confirm the committed rows and lifecycle events in the real SQLite database', async () => {
    const persisted = readPersistedSubmission(submitted.id);
    expect(persisted.row, `submission ${submitted.id} should be committed to ${databasePath}`).toBeTruthy();
    expect(persisted.row).toMatchObject({
      id: submitted.id,
      author_id: submitted.author_id,
      username: 'alice',
      snapshot_id: submitted.current_snapshot_id,
      revision_number: 1,
      repo_url: repositoryUrl,
      repo_owner: 'wislap',
      repo_name: repositoryName,
      plugin_name: pluginName,
      plugin_slug: 'lifekit',
      description,
      zone_slug: 'function',
    });
    expect(persisted.row?.status.toLowerCase()).toBe('submitted');
    expect(persisted.row?.decision).toBeNull();
    expect(persisted.row?.submitted_at).toBeTruthy();
    expect(JSON.parse(persisted.row?.tags ?? '[]')).toEqual(['工具']);
    expect(JSON.parse(persisted.row?.metadata ?? '{}')).toEqual({ source: 'web_upload' });
    expect(persisted.events.map(({ event_type }) => event_type.toLowerCase())).toEqual([
      'draft_created',
      'submitted',
    ]);
  });

  await test.step('grant the reviewer idempotently and verify the same submission in admin UI and API', async () => {
    await ensureReviewerRole(browser);
    const reviewerContext = await browser.newContext();
    const reviewerPage = await reviewerContext.newPage();
    try {
      await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
      await expect(reviewerPage.getByRole('heading', { name: '仪表盘' })).toBeVisible();
      const reviewer = await getMarketJson<CurrentUserProjection>(reviewerPage, '/auth/me');
      expect(reviewer).toMatchObject({
        username: 'reviewer',
        email: accounts.reviewer.email,
        email_verified: true,
      });
      expect(reviewer.permissions).toContain('plugin:review');

      const adminSubmissions = await getMarketJson<Paginated<Submission>>(
        reviewerPage,
        `/admin/review/submissions?q=${encodeURIComponent(pluginName)}&page_size=100`,
      );
      expect(adminSubmissions.items).toHaveLength(1);
      expect(adminSubmissions.items[0]).toMatchObject({
        id: submitted.id,
        author_id: submitted.author_id,
        author_name: 'Alice Demo',
        status: 'submitted',
        decision: null,
        current_snapshot_id: submitted.current_snapshot_id,
        current_snapshot: {
          repo_url: repositoryUrl,
          plugin_name: pluginName,
          plugin_slug: 'lifekit',
        },
      });

      await reviewerPage.goto(`/#/admin/review/workspace?submission=${submitted.id}`);
      await expect(reviewerPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
      await reviewerPage.getByPlaceholder('搜索插件、仓库...').fill(pluginName);
      const queueItem = reviewerPage.locator('aside').locator('button').filter({ hasText: pluginName });
      await expect(queueItem).toHaveCount(1);
      await queueItem.click();
      await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();
      await expect(reviewerPage.getByText(`wislap/${repositoryName}`)).toBeVisible();
      await expect(reviewerPage.getByText('已提交').first()).toBeVisible();
    } finally {
      await reviewerContext.close();
    }
  });

  await test.step('withdraw the verified fixture submission through the author API', async () => {
    const response = await page.context().request.post(
      `${API_BASE_URL}/review/submissions/${submitted.id}/withdraw`,
      {
        headers: { authorization: `Bearer ${await marketToken(page)}` },
        data: { note: 'E2E fixture cleanup after author and reviewer verification' },
      },
    );
    const body = await response.text();
    expect(response.status(), body).toBe(200);
    expect(JSON.parse(body) as Submission).toMatchObject({
      id: submitted.id,
      status: 'closed',
      decision: 'canceled',
    });
  });
});
