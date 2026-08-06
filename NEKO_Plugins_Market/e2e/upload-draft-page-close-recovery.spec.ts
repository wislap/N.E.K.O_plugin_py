import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type Page, type Request, test } from '@playwright/test';

import {
  apiJson,
  type LoginCredentials,
  loginThroughOry,
} from './market-auth-helpers';

type SubmissionSnapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  resolved_commit: string | null;
  plugin_name: string;
  plugin_slug: string;
};

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  submitted_at: string | null;
  current_snapshot_id: number | null;
  current_snapshot: SubmissionSnapshot | null;
};

type SubmissionDetail = Submission & {
  snapshots: SubmissionSnapshot[];
  events: Array<{ id: number; event_type: string }>;
};

type Paginated<T> = {
  items: T[];
};

type PersistedSubmission = {
  id: number;
  author_id: number;
  status: string;
  submitted_at: string | null;
  current_snapshot_id: number;
  current_review_case_id: number | null;
};

type PersistedSnapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  resolved_commit: string | null;
  plugin_name: string;
  plugin_slug: string;
};

type PersistedEvent = {
  id: number;
  event_type: string;
};

const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
} satisfies LoginCredentials;

const repositoryUrl = 'https://github.com/wangjunyu200708/n.e.k.o_plugin_mijia';
const pluginSlug = 'mijia';
const draftPath = '/api/v1/review/submissions/drafts';
const submitPath = /^\/api\/v1\/review\/submissions\/(\d+)\/submit$/;
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');

function readPersistedLifecycle(submissionId: number) {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submissions = database.prepare(`
      SELECT
        id,
        author_id,
        status,
        submitted_at,
        current_snapshot_id,
        current_review_case_id
      FROM plugin_submissions
      WHERE id = ?
    `).all(submissionId) as PersistedSubmission[];
    const snapshots = database.prepare(`
      SELECT
        id,
        revision_number,
        repo_url,
        resolved_commit,
        plugin_name,
        plugin_slug
      FROM plugin_submission_snapshots
      WHERE submission_id = ?
      ORDER BY revision_number
    `).all(submissionId) as PersistedSnapshot[];
    const events = database.prepare(`
      SELECT id, event_type
      FROM plugin_review_events
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as PersistedEvent[];
    const reviewJobs = database.prepare(`
      SELECT id
      FROM plugin_review_jobs
      WHERE snapshot_id IN (
        SELECT id FROM plugin_submission_snapshots WHERE submission_id = ?
      )
      ORDER BY id
    `).all(submissionId) as Array<{ id: number }>;
    const reviewCases = database.prepare(`
      SELECT id
      FROM plugin_review_cases
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as Array<{ id: number }>;
    const plugins = database.prepare(`
      SELECT id
      FROM plugins
      WHERE slug = ?
      ORDER BY id
    `).all(pluginSlug) as Array<{ id: number }>;
    const notifications = submissions.length === 1
      ? database.prepare(`
          SELECT id
          FROM notifications
          WHERE user_id = ?
            AND (
              target_url = ?
              OR dedupe_key LIKE ?
            )
          ORDER BY id
        `).all(
          submissions[0].author_id,
          `/my/plugins?submission=${submissionId}`,
          `review:${submissionId}:%`,
        ) as Array<{ id: number }>
      : [];
    const integrity = database.prepare('PRAGMA integrity_check').get() as { integrity_check: string };
    const foreignKeyViolations = database.prepare('PRAGMA foreign_key_check').all();
    return {
      submissions,
      snapshots,
      events,
      reviewJobs,
      reviewCases,
      plugins,
      notifications,
      integrity: integrity.integrity_check,
      foreignKeyViolations,
    };
  } finally {
    database.close();
  }
}

async function fillUpload(page: Page, pluginName: string, readRepository: boolean) {
  await page.getByLabel('仓库 URL').fill(repositoryUrl);
  await page.getByLabel('插件名称').fill(pluginName);
  await page.getByLabel('简介').fill('Recover the durable draft after its original browser page closes.');
  await page.getByRole('combobox').filter({ has: page.getByText('选择分区') }).click();
  await page.getByRole('option', { name: '功能区' }).click();
  await page.getByRole('button', { name: '工具', exact: true }).click();
  if (!readRepository) return null;

  const previewResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === '/api/v1/review/submissions/repository-preview'
  ));
  await page.getByRole('button', { name: '读取仓库信息' }).click();
  const previewResponse = await previewResponsePromise;
  const previewBody = await previewResponse.text();
  expect(previewResponse.status(), previewBody).toBe(200);
  const preview = JSON.parse(previewBody) as {
    resolved_commit: string;
  };
  expect(preview.resolved_commit).toMatch(/^[0-9a-f]{40}$/);
  await expect(page.getByText('仓库信息已读取')).toBeVisible();
  return preview;
}

test.afterEach(async ({ context }) => {
  await context.unrouteAll({ behavior: 'ignoreErrors' });
});

test('a draft survives its page closing before submit reaches Market and remains recoverable', async ({ context, page }) => {
  test.setTimeout(120_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Interrupted draft recovery ${unique}`;
  let draftRequestCount = 0;
  let draftResponseCount = 0;
  let submitRequestCount = 0;
  let submitResponseCount = 0;
  let failedSubmitRequestCount = 0;

  const countRequest = (request: Request) => {
    if (request.method() !== 'POST') return;
    const pathname = new URL(request.url()).pathname;
    if (pathname === draftPath) draftRequestCount += 1;
    if (submitPath.test(pathname)) submitRequestCount += 1;
  };
  page.on('request', countRequest);
  page.on('response', (response) => {
    if (response.request().method() !== 'POST') return;
    const pathname = new URL(response.url()).pathname;
    if (pathname === draftPath) draftResponseCount += 1;
    if (submitPath.test(pathname)) submitResponseCount += 1;
  });
  page.on('requestfailed', (request) => {
    if (request.method() === 'POST' && submitPath.test(new URL(request.url()).pathname)) {
      failedSubmitRequestCount += 1;
    }
  });

  let blockedSubmitRequest!: Request;
  let resolveBlockedSubmit!: () => void;
  const blockedSubmitPromise = new Promise<void>((resolve) => {
    resolveBlockedSubmit = resolve;
  });
  await context.route('**/api/v1/review/submissions/*/submit', async (route) => {
    blockedSubmitRequest = route.request();
    resolveBlockedSubmit();
    // Deliberately abort at the browser boundary. No route.fetch/continue call
    // is allowed before the originating page is closed.
    await route.abort('aborted');
  });

  await loginThroughOry(page, alice, '/upload');
  const preview = await fillUpload(page, pluginName, true);
  const draftResponsePromise = page.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === draftPath
  ));
  await page.getByRole('button', { name: '提交审核申请' }).click();
  const [draftResponse] = await Promise.all([
    draftResponsePromise,
    blockedSubmitPromise,
  ]);
  const draftBody = await draftResponse.text();
  expect(draftResponse.status(), draftBody).toBe(201);
  const draft = JSON.parse(draftBody) as Submission;
  expect(draft).toMatchObject({
    status: 'draft',
    submitted_at: null,
    current_snapshot: {
      revision_number: 1,
      repo_url: repositoryUrl,
      resolved_commit: preview?.resolved_commit,
      plugin_name: pluginName,
      plugin_slug: pluginSlug,
    },
  });
  expect(blockedSubmitRequest.method()).toBe('POST');
  expect(new URL(blockedSubmitRequest.url()).pathname).toBe(
    `/api/v1/review/submissions/${draft.id}/submit`,
  );
  await page.close({ runBeforeUnload: false });

  await expect.poll(() => failedSubmitRequestCount, {
    message: 'The submit cancelled at the closed browser page must settle as failed',
  }).toBe(1);
  expect(draftRequestCount).toBe(1);
  expect(draftResponseCount).toBe(1);
  expect(submitRequestCount).toBe(1);
  expect(submitResponseCount).toBe(0);

  const interrupted = readPersistedLifecycle(draft.id);
  expect(interrupted.integrity).toBe('ok');
  expect(interrupted.foreignKeyViolations).toEqual([]);
  expect(interrupted.submissions).toEqual([expect.objectContaining({
    id: draft.id,
    status: expect.stringMatching(/^draft$/i),
    submitted_at: null,
    current_snapshot_id: draft.current_snapshot_id,
    current_review_case_id: null,
  })]);
  expect(interrupted.snapshots).toEqual([expect.objectContaining({
    id: draft.current_snapshot_id,
    revision_number: 1,
    repo_url: repositoryUrl,
    resolved_commit: preview?.resolved_commit,
    plugin_name: pluginName,
    plugin_slug: pluginSlug,
  })]);
  expect(interrupted.events.map(({ event_type: eventType }) => eventType.toLowerCase())).toEqual([
    'draft_created',
  ]);
  expect(interrupted.reviewJobs).toEqual([]);
  expect(interrupted.reviewCases).toEqual([]);
  expect(interrupted.plugins).toEqual([]);
  expect(interrupted.notifications).toEqual([]);

  const interruptedTraffic = {
    draftRequestCount,
    draftResponseCount,
    submitRequestCount,
    submitResponseCount,
    failedSubmitRequestCount,
  };
  await new Promise((resolve) => setTimeout(resolve, 750));
  expect({
    draftRequestCount,
    draftResponseCount,
    submitRequestCount,
    submitResponseCount,
    failedSubmitRequestCount,
  }).toEqual(interruptedTraffic);

  await context.unroute('**/api/v1/review/submissions/*/submit');
  const recoveryPage = await context.newPage();
  await recoveryPage.goto('/#/upload');
  await expect(recoveryPage.getByRole('heading', { name: '提交插件申请' })).toBeVisible();
  await fillUpload(recoveryPage, pluginName, false);

  let recoveryDraftRequests = 0;
  let recoverySubmitRequests = 0;
  recoveryPage.on('request', (request) => {
    if (request.method() !== 'POST') return;
    const pathname = new URL(request.url()).pathname;
    if (pathname === draftPath) recoveryDraftRequests += 1;
    if (submitPath.test(pathname)) recoverySubmitRequests += 1;
  });
  const conflictResponsePromise = recoveryPage.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === draftPath
  ));
  await recoveryPage.getByRole('button', { name: '提交审核申请' }).click();
  const conflictResponse = await conflictResponsePromise;
  const conflictBody = await conflictResponse.text();
  expect(conflictResponse.status(), conflictBody).toBe(409);
  expect(JSON.parse(conflictBody)).toMatchObject({
    detail: {
      code: 'open_submission_exists',
      submission_id: draft.id,
    },
  });
  const recoveryLink = recoveryPage.getByRole('link', { name: '打开已有申请并提交更新' });
  await expect(recoveryLink).toBeVisible();
  await expect(recoveryPage.getByRole('button', { name: '提交审核申请' })).toBeEnabled();

  await new Promise((resolve) => setTimeout(resolve, 750));
  expect(recoveryDraftRequests).toBe(1);
  expect(recoverySubmitRequests).toBe(0);
  expect(readPersistedLifecycle(draft.id)).toEqual(interrupted);

  const mine = await apiJson<Paginated<Submission>>(
    recoveryPage,
    'GET',
    `/review/submissions/mine?q=${encodeURIComponent(pluginName)}&page_size=100`,
  );
  const matches = mine.items.filter((item) => (
    item.current_snapshot?.repo_url === repositoryUrl
    && item.current_snapshot.plugin_name === pluginName
  ));
  expect(matches).toHaveLength(1);
  expect(matches[0]).toMatchObject({
    id: draft.id,
    status: 'draft',
    current_snapshot_id: draft.current_snapshot_id,
  });

  const detail = await apiJson<SubmissionDetail>(
    recoveryPage,
    'GET',
    `/review/submissions/${draft.id}`,
  );
  expect(detail).toMatchObject({
    id: draft.id,
    status: 'draft',
    submitted_at: null,
    current_snapshot_id: draft.current_snapshot_id,
  });
  expect(detail.snapshots).toHaveLength(1);
  expect(detail.events.map(({ event_type: eventType }) => eventType)).toEqual(['draft_created']);

  await recoveryLink.click();
  await expect(recoveryPage).toHaveURL(new RegExp(`#/my/plugins\\?submission=${draft.id}$`));
  const detailDialog = recoveryPage.getByRole('dialog', { name: pluginName });
  await expect(detailDialog).toBeVisible();
  await expect(detailDialog.getByText(`申请 #${draft.id} · Revision 1`)).toBeVisible();
  await expect(detailDialog.getByText('草稿', { exact: true })).toBeVisible();

  const continueDraftAction = detailDialog.getByRole('button', {
    name: /^(继续提交草稿|提交当前草稿|提交审核申请)$/,
  });
  if (await continueDraftAction.count() === 0) {
    await detailDialog.locator('aside nav').getByRole('button', { name: /^版本更新/ }).click();
    await expect(detailDialog.getByRole('button', { name: '提交新 Revision' })).toBeVisible();
  }
  const draftHasNoRecoveryAction = await continueDraftAction.count() === 0;
  test.fail(
    draftHasNoRecoveryAction,
    'Project-N-E-K-O/N.E.K.O-PluginMarket#67: a recovered durable draft has no UI submit action',
  );
  await expect(continueDraftAction).toHaveCount(1);

  const recoveredSubmitResponsePromise = recoveryPage.waitForResponse((response) => (
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === `/api/v1/review/submissions/${draft.id}/submit`
  ));
  await continueDraftAction.click();
  const recoveredSubmitResponse = await recoveredSubmitResponsePromise;
  const recoveredSubmitBody = await recoveredSubmitResponse.text();
  expect(recoveredSubmitResponse.status(), recoveredSubmitBody).toBe(200);
  expect(JSON.parse(recoveredSubmitBody)).toMatchObject({
    id: draft.id,
    status: 'submitted',
    current_snapshot_id: draft.current_snapshot_id,
  });

  await new Promise((resolve) => setTimeout(resolve, 750));
  expect(recoverySubmitRequests).toBe(1);
  const recovered = readPersistedLifecycle(draft.id);
  expect(recovered.submissions).toEqual([expect.objectContaining({
    id: draft.id,
    status: expect.stringMatching(/^submitted$/i),
    current_snapshot_id: draft.current_snapshot_id,
    current_review_case_id: null,
  })]);
  expect(recovered.submissions[0].submitted_at).toBeTruthy();
  expect(recovered.snapshots).toEqual(interrupted.snapshots);
  expect(recovered.events.map(({ event_type: eventType }) => eventType.toLowerCase())).toEqual([
    'draft_created',
    'submitted',
  ]);
  expect(recovered.reviewJobs).toHaveLength(1);
  expect(recovered.reviewCases).toEqual([]);
  expect(recovered.plugins).toEqual([]);
  expect(recovered.notifications).toEqual([]);
  expect(recovered.integrity).toBe('ok');
  expect(recovered.foreignKeyViolations).toEqual([]);
});
