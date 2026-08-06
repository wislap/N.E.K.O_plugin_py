import { randomUUID } from 'node:crypto';
import { createServer, type Server } from 'node:http';

import { expect, type Page, test } from '@playwright/test';

type Submission = {
  id: number;
  status: string;
  current_snapshot: {
    revision_number: number;
    repo_url: string;
  } | null;
  snapshots?: Array<{ revision_number: number }>;
};

type Paginated<T> = {
  items: T[];
  total: number;
};

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://localhost:8000/api/v1';
const GITHUB_FIXTURE_URL = 'http://127.0.0.1:4399';
const COMMIT_SHA = 'c'.repeat(40);
const repositoryAttempts = new Map<string, number>();
const submitAttempts = new Map<string, number>();
let fixtureServer: Server;

async function loginThroughOry(page: Page) {
  await page.goto('/#/login?next=%2Fupload');
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page
    .locator('input[name="identifier"], input[name="traits.email"], input[type="email"]')
    .first()
    .fill('alice@neko-demo.com');
  await page
    .locator('input[name="password"], input[type="password"]')
    .first()
    .fill('password123');
  await page.locator('form').first().locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname !== '/auth');
  if (new URL(page.url()).pathname === '/oauth2/consent') {
    await page.getByRole('button', { name: '确认授权' }).click();
  }
  await expect(page).toHaveURL(/#\/upload$/);
  await expect.poll(() => page.evaluate(() => localStorage.getItem('token'))).toBeTruthy();
}

async function marketToken(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('token'));
  expect(token).toBeTruthy();
  return token as string;
}

async function mineForRepository(page: Page, repositoryName: string) {
  const response = await page.context().request.get(
    `${API_BASE_URL}/review/submissions/mine?q=${encodeURIComponent(repositoryName)}&page_size=100`,
    { headers: { authorization: `Bearer ${await marketToken(page)}` } },
  );
  expect(response.status()).toBe(200);
  return response.json() as Promise<Paginated<Submission>>;
}

function githubPayload(pathname: string) {
  if (/\/commits\/main$/.test(pathname)) {
    return { status: 200, body: { sha: COMMIT_SHA } };
  }
  if (/\/contents\/plugin\.toml$/.test(pathname)
    || /\/license$/.test(pathname)
    || /\/contents\/\.github\/workflows\/verify\.yml$/.test(pathname)) {
    return { status: 404, body: { message: 'Not Found' } };
  }
  return {
    status: 200,
    body: { private: false, default_branch: 'main', description: 'Controlled E2E repository' },
  };
}

function respondJson(response: import('node:http').ServerResponse, status: number, body: unknown) {
  response.writeHead(status, { 'content-type': 'application/json' });
  response.end(JSON.stringify(body));
}

test.beforeAll(async () => {
  expect(
    process.env.GITHUB_API_BASE_URL,
    'Run this spec with the Market GitHub API boundary pointed at the local fixture',
  ).toBe(GITHUB_FIXTURE_URL);

  fixtureServer = createServer((request, response) => {
    const url = new URL(request.url ?? '/', GITHUB_FIXTURE_URL);
    const repositoryMatch = url.pathname.match(/^\/repos\/[^/]+\/(n\.e\.k\.o_plugin_[^/]+)$/);
    if (repositoryMatch) {
      const repository = repositoryMatch[1];
      const attempt = (repositoryAttempts.get(repository) ?? 0) + 1;
      repositoryAttempts.set(repository, attempt);
      if (repository.startsWith('n.e.k.o_plugin_missing_once_') && attempt === 1) {
        respondJson(response, 404, { message: 'Not Found' });
        return;
      }
      if (repository.startsWith('n.e.k.o_plugin_rate_limited_once_') && attempt === 1) {
        respondJson(response, 429, { message: 'API rate limit exceeded' });
        return;
      }
      if (repository.startsWith('n.e.k.o_plugin_timeout_once_') && attempt === 1) {
        setTimeout(() => {
          if (!response.writableEnded) {
            const result = githubPayload(url.pathname);
            respondJson(response, result.status, result.body);
          }
        }, 600);
        return;
      }
    }
    const submitMatch = url.pathname.match(
      /^\/repos\/[^/]+\/(n\.e\.k\.o_plugin_submit_(?:rate_limited|timeout)_once_[^/]+)\/commits\/[^/]+$/,
    );
    if (submitMatch) {
      const repository = submitMatch[1];
      const attempt = (submitAttempts.get(repository) ?? 0) + 1;
      submitAttempts.set(repository, attempt);
      // Repository preview resolves the commit first. Fail the second resolution,
      // which is the submit boundary for the already-persisted draft.
      if (attempt === 2 && repository.startsWith('n.e.k.o_plugin_submit_rate_limited_once_')) {
        respondJson(response, 429, { message: 'API rate limit exceeded' });
        return;
      }
      if (attempt === 2 && repository.startsWith('n.e.k.o_plugin_submit_timeout_once_')) {
        setTimeout(() => {
          if (!response.writableEnded) {
            const result = githubPayload(url.pathname);
            respondJson(response, result.status, result.body);
          }
        }, 600);
        return;
      }
    }
    const result = githubPayload(url.pathname);
    respondJson(response, result.status, result.body);
  });
  await new Promise<void>((resolve, reject) => {
    fixtureServer.once('error', reject);
    fixtureServer.listen(4399, '127.0.0.1', resolve);
  });
});

test.afterAll(async () => {
  if (fixtureServer) {
    await new Promise<void>((resolve, reject) => fixtureServer.close((error) => (
      error ? reject(error) : resolve()
    )));
  }
});

async function fillUploadForm(page: Page, repositoryUrl: string, pluginName: string) {
  await page.getByLabel('仓库 URL').fill(repositoryUrl);
  await page.getByLabel('插件名称').fill(pluginName);
  await page.getByLabel('简介').fill(`${pluginName} failure recovery`);
  await page.getByRole('combobox').click();
  await page.getByRole('option', { name: '功能区' }).click();
  await page.getByRole('button', { name: '工具', exact: true }).click();
}

async function authenticatedRequest(
  page: Page,
  method: 'GET' | 'POST',
  pathname: string,
  data?: Record<string, unknown>,
) {
  return page.context().request.fetch(`${API_BASE_URL}${pathname}`, {
    method,
    headers: { authorization: `Bearer ${await marketToken(page)}` },
    data,
  });
}

async function expectFailedPreviewThenSingleSuccessfulSubmission(
  page: Page,
  failureKind: 'missing_once' | 'rate_limited_once' | 'timeout_once',
  expectedError: RegExp,
) {
  const suffix = `${Date.now().toString(36)}_${randomUUID().slice(0, 8)}`;
  const repositoryName = `n.e.k.o_plugin_${failureKind}_${suffix}`;
  const repositoryUrl = `https://github.com/neko-e2e/${repositoryName}`;
  const pluginName = `GitHub ${failureKind} Recovery ${suffix}`;

  await loginThroughOry(page);
  await fillUploadForm(page, repositoryUrl, pluginName);

  const failedPreview = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname.endsWith('/review/submissions/repository-preview')
  ));
  await page.getByRole('button', { name: '读取仓库信息' }).click();
  expect((await failedPreview).status()).toBe(400);
  await expect(page.getByText(expectedError)).toBeVisible();
  expect(await mineForRepository(page, repositoryName)).toMatchObject({ total: 0, items: [] });

  const recoveredPreview = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname.endsWith('/review/submissions/repository-preview')
  ));
  await page.getByRole('button', { name: '读取仓库信息' }).click();
  expect((await recoveredPreview).status()).toBe(200);
  await expect(page.getByText('仓库信息已读取')).toBeVisible();

  await page.getByRole('button', { name: '提交审核申请' }).click();
  await expect(page).toHaveURL(/#\/my\/plugins\?submission=\d+$/);

  const persisted = await mineForRepository(page, repositoryName);
  expect(persisted.total).toBe(1);
  expect(persisted.items).toHaveLength(1);
  expect(persisted.items[0]).toMatchObject({
    status: 'submitted',
    current_snapshot: {
      revision_number: 1,
      repo_url: repositoryUrl,
    },
  });
}

test('repository 404 is understandable and retry creates exactly one revision', async ({ page }) => {
  await expectFailedPreviewThenSingleSuccessfulSubmission(
    page,
    'missing_once',
    /GitHub 仓库不存在或不可公开访问/,
  );
});

test('GitHub rate limiting is retryable without a ghost submission', async ({ page }) => {
  await expectFailedPreviewThenSingleSuccessfulSubmission(
    page,
    'rate_limited_once',
    /GitHub API 请求额度已用尽，请稍后重试/,
  );
});

test('GitHub timeout is retryable without duplicate revisions', async ({ page }) => {
  test.setTimeout(45_000);
  await expectFailedPreviewThenSingleSuccessfulSubmission(
    page,
    'timeout_once',
    /GitHub 仓库信息暂时无法读取/,
  );
});

async function expectFailedSubmitThenSingleSuccessfulRevision(
  page: Page,
  failureKind: 'rate_limited' | 'timeout',
  expectedError: RegExp,
) {
  const suffix = `${Date.now().toString(36)}_${randomUUID().slice(0, 8)}`;
  const repositoryName = `n.e.k.o_plugin_submit_${failureKind}_once_${suffix}`;
  const repositoryUrl = `https://github.com/neko-e2e/${repositoryName}`;
  const pluginName = `GitHub submit ${failureKind} Recovery ${suffix}`;

  await loginThroughOry(page);
  const previewResponse = await authenticatedRequest(
    page,
    'POST',
    '/review/submissions/repository-preview',
    { repo_url: repositoryUrl, submitted_ref: 'main' },
  );
  expect(previewResponse.status(), await previewResponse.text()).toBe(200);
  const preview = await previewResponse.json() as {
    submitted_ref: string;
    resolved_commit: string;
    commit_url: string;
  };

  const draftResponse = await authenticatedRequest(page, 'POST', '/review/submissions/drafts', {
    repo_url: repositoryUrl,
    plugin_name: pluginName,
    plugin_slug: repositoryName.replace('n.e.k.o_plugin_', ''),
    description: `${pluginName} submit recovery`,
    zone_slug: 'function',
    tags: ['E2E'],
    submitted_ref: preview.submitted_ref,
    resolved_commit: preview.resolved_commit,
    commit_url: preview.commit_url,
    metadata: { source: 'github_submit_failure_e2e' },
  });
  expect(draftResponse.status(), await draftResponse.text()).toBe(201);
  const draft = await draftResponse.json() as Submission;

  const failedSubmit = await authenticatedRequest(
    page,
    'POST',
    `/review/submissions/${draft.id}/submit`,
    { note: 'First submit should hit the controlled GitHub failure' },
  );
  expect(failedSubmit.status()).toBe(400);
  expect(await failedSubmit.text()).toMatch(expectedError);

  const afterFailure = await mineForRepository(page, repositoryName);
  expect(afterFailure.total).toBe(1);
  expect(afterFailure.items).toHaveLength(1);
  expect(afterFailure.items[0]).toMatchObject({
    id: draft.id,
    status: 'draft',
    current_snapshot: { revision_number: 1, repo_url: repositoryUrl },
  });

  const recoveredSubmit = await authenticatedRequest(
    page,
    'POST',
    `/review/submissions/${draft.id}/submit`,
    { note: 'Retry the same draft after GitHub recovers' },
  );
  expect(recoveredSubmit.status(), await recoveredSubmit.text()).toBe(200);

  const persisted = await mineForRepository(page, repositoryName);
  expect(persisted.total).toBe(1);
  expect(persisted.items).toHaveLength(1);
  expect(persisted.items[0]).toMatchObject({
    id: draft.id,
    status: 'submitted',
    current_snapshot: { revision_number: 1, repo_url: repositoryUrl },
  });
  const detailResponse = await authenticatedRequest(
    page,
    'GET',
    `/review/submissions/${draft.id}`,
  );
  expect(detailResponse.status(), await detailResponse.text()).toBe(200);
  const detail = await detailResponse.json() as Submission;
  expect(detail.snapshots).toHaveLength(1);
  expect(detail.snapshots?.map(({ revision_number: revision }) => revision)).toEqual([1]);
}

test('rate-limited submit retries the same draft without a ghost revision', async ({ page }) => {
  await expectFailedSubmitThenSingleSuccessfulRevision(
    page,
    'rate_limited',
    /GitHub API \u8bf7\u6c42\u989d\u5ea6\u5df2\u7528\u5c3d\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5/,
  );
});

test('timed-out submit retries the same draft without a duplicate revision', async ({ page }) => {
  await expectFailedSubmitThenSingleSuccessfulRevision(
    page,
    'timeout',
    /GitHub commit \u89e3\u6790\u6682\u65f6\u5931\u8d25/,
  );
});
