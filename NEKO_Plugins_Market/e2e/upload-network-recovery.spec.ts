import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test } from '@playwright/test';

import {
  apiJson,
  type LoginCredentials,
  loginThroughOry,
} from './market-auth-helpers';

type SubmissionSnapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  plugin_name: string;
  plugin_slug: string;
};

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  current_snapshot_id: number | null;
  current_snapshot: SubmissionSnapshot | null;
};

type SubmissionDetail = Submission & {
  snapshots: SubmissionSnapshot[];
  events: Array<{ event_type: string }>;
};

type Paginated<T> = {
  items: T[];
  total: number;
};

type PersistedSubmission = {
  id: number;
  status: string;
  current_snapshot_id: number;
};

type PersistedSnapshot = {
  id: number;
  revision_number: number;
};

type PersistedEvent = {
  event_type: string;
};

const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
} satisfies LoginCredentials;

const repositoryUrl = 'https://github.com/wislap/n.e.k.o_plugin_lifekit';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');
const submitRoute = /\/api\/v1\/review\/submissions\/\d+\/submit$/;

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'ignoreErrors' });
});

function readPersistedResult(pluginName: string) {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submissions = database.prepare(`
      SELECT
        submission.id,
        submission.status,
        submission.current_snapshot_id
      FROM plugin_submissions AS submission
      JOIN plugin_submission_snapshots AS snapshot
        ON snapshot.id = submission.current_snapshot_id
      WHERE snapshot.plugin_name = ?
        AND lower(snapshot.repo_url) = lower(?)
      ORDER BY submission.id
    `).all(pluginName, repositoryUrl) as PersistedSubmission[];

    const submissionId = submissions[0]?.id ?? -1;
    const snapshots = database.prepare(`
      SELECT id, revision_number
      FROM plugin_submission_snapshots
      WHERE submission_id = ?
      ORDER BY revision_number
    `).all(submissionId) as PersistedSnapshot[];
    const events = database.prepare(`
      SELECT event_type
      FROM plugin_review_events
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as PersistedEvent[];

    return { submissions, snapshots, events };
  } finally {
    database.close();
  }
}

test('an upload remains recoverable when the browser loses the successful submit response', async ({ page }) => {
  test.setTimeout(90_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Unknown result recovery ${unique}`;
  const description = `Recover the committed application after a lost response (${unique}).`;
  let submitRequestCount = 0;
  let interceptedSubmitCount = 0;

  page.on('request', (request) => {
    if (request.method() === 'POST' && submitRoute.test(new URL(request.url()).pathname)) {
      submitRequestCount += 1;
    }
  });

  await loginThroughOry(page, alice, '/upload');
  await page.getByLabel('仓库 URL').fill(repositoryUrl);
  await page.getByLabel('插件名称').fill(pluginName);
  await page.getByLabel('简介').fill(description);
  await page.getByRole('combobox').filter({ has: page.getByText('选择分区') }).click();
  await page.getByRole('option', { name: '功能区' }).click();
  await page.getByRole('button', { name: '工具', exact: true }).click();

  const previewResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/review/submissions/repository-preview'
  ));
  await page.getByRole('button', { name: '读取仓库信息' }).click();
  const previewResponse = await previewResponsePromise;
  expect(previewResponse.status(), await previewResponse.text()).toBe(200);
  await expect(page.getByText('仓库信息已读取')).toBeVisible();

  let resolveCommitted!: (submission: Submission) => void;
  let rejectCommitted!: (error: unknown) => void;
  const committedSubmissionPromise = new Promise<Submission>((resolve, reject) => {
    resolveCommitted = resolve;
    rejectCommitted = reject;
  });
  await page.route('**/api/v1/review/submissions/*/submit', async (route) => {
    interceptedSubmitCount += 1;
    try {
      const backendResponse = await route.fetch();
      const body = await backendResponse.text();
      if (backendResponse.status() !== 200) {
        await route.fulfill({ response: backendResponse, body });
        rejectCommitted(new Error(`real submit returned ${backendResponse.status()}: ${body}`));
        return;
      }

      const submitted = JSON.parse(body) as Submission;
      await route.abort('connectionreset');
      resolveCommitted(submitted);
    } catch (error) {
      rejectCommitted(error);
      await route.abort('failed').catch(() => undefined);
    }
  });

  const firstDraftResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/review/submissions/drafts'
  ));
  const submitButton = page.getByRole('button', { name: '提交审核申请' });
  await submitButton.click();

  const [firstDraftResponse, committed] = await Promise.all([
    firstDraftResponsePromise,
    committedSubmissionPromise,
  ]);
  const firstDraftBody = await firstDraftResponse.text();
  expect(firstDraftResponse.status(), firstDraftBody).toBe(201);
  const firstDraft = JSON.parse(firstDraftBody) as Submission;
  expect(firstDraft).toMatchObject({ id: committed.id, status: 'draft' });
  expect(committed).toMatchObject({
    id: firstDraft.id,
    status: 'submitted',
    current_snapshot_id: firstDraft.current_snapshot_id,
  });

  await expect(page.locator('main form')).toContainText('Failed to fetch');
  await expect(submitButton).toBeEnabled();
  await expect(submitButton).toHaveText(/提交审核申请/);

  await page.unroute('**/api/v1/review/submissions/*/submit');
  const retryDraftResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/review/submissions/drafts'
  ));
  await submitButton.click();
  const retryDraftResponse = await retryDraftResponsePromise;
  const retryDraftBody = await retryDraftResponse.text();
  expect(retryDraftResponse.status(), retryDraftBody).toBe(409);
  expect(JSON.parse(retryDraftBody)).toMatchObject({
    detail: {
      code: 'open_submission_exists',
      submission_id: committed.id,
    },
  });

  const recoveryLink = page.getByRole('link', { name: '打开已有申请并提交更新' });
  await expect(recoveryLink).toBeVisible();
  await page.waitForTimeout(500);
  expect(interceptedSubmitCount).toBe(1);
  expect(submitRequestCount).toBe(1);

  await recoveryLink.click();
  await expect(page).toHaveURL(new RegExp(`#/my/plugins\\?submission=${committed.id}$`));
  const detailDialog = page.getByRole('dialog', { name: pluginName });
  await expect(detailDialog).toBeVisible();
  await expect(detailDialog.getByText(`申请 #${committed.id} · Revision 1`)).toBeVisible();

  const mine = await apiJson<Paginated<Submission>>(
    page,
    'GET',
    `/review/submissions/mine?q=${encodeURIComponent(pluginName)}&page_size=100`,
  );
  const matches = mine.items.filter((submission) => (
    submission.current_snapshot?.plugin_name === pluginName
    && submission.current_snapshot.repo_url === repositoryUrl
  ));
  expect(matches).toHaveLength(1);
  expect(matches[0]).toMatchObject({
    id: committed.id,
    status: 'submitted',
    current_snapshot: {
      revision_number: 1,
      plugin_slug: 'lifekit',
    },
  });

  const detail = await apiJson<SubmissionDetail>(
    page,
    'GET',
    `/review/submissions/${committed.id}`,
  );
  expect(detail.snapshots).toHaveLength(1);
  expect(detail.snapshots[0]).toMatchObject({
    id: committed.current_snapshot_id,
    revision_number: 1,
    plugin_name: pluginName,
  });
  expect(detail.events.map(({ event_type: eventType }) => eventType)).toEqual([
    'draft_created',
    'submitted',
  ]);

  const persisted = readPersistedResult(pluginName);
  expect(persisted.submissions).toHaveLength(1);
  expect(persisted.submissions[0]).toMatchObject({
    id: committed.id,
    current_snapshot_id: committed.current_snapshot_id,
  });
  expect(persisted.submissions[0].status.toLowerCase()).toBe('submitted');
  expect(persisted.snapshots).toEqual([{
    id: committed.current_snapshot_id,
    revision_number: 1,
  }]);
  expect(persisted.events.map(({ event_type: eventType }) => eventType.toLowerCase())).toEqual([
    'draft_created',
    'submitted',
  ]);
});
