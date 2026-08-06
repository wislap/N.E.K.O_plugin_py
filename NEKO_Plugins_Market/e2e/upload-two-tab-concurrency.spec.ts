import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  expect,
  test,
  type Page,
  type Request,
  type Response,
  type Route,
} from '@playwright/test';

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
  current_snapshot_id: number | null;
};

type PersistedSnapshot = {
  id: number;
  submission_id: number;
  revision_number: number;
  resolved_commit: string | null;
};

type PersistedEvent = {
  id: number;
  submission_id: number;
  event_type: string;
};

type PersistenceBaseline = {
  submissionIds: number[];
  eventIds: number[];
};

type WriteMonitor = {
  draftRequests: Request[];
  draftResponses: Response[];
  submitRequests: Request[];
  submitResponses: Response[];
  failedRequests: Request[];
  pendingRequests: Set<Request>;
  serverErrors: Response[];
  stop: () => void;
};

const alice = {
  email: 'alice@neko-demo.com',
  password: 'password123',
} satisfies LoginCredentials;

const repositoryUrl = 'https://github.com/wislap/n.e.k.o_plugin_yunwan_test';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');
const draftPath = '/api/v1/review/submissions/drafts';
const submitPath = /^\/api\/v1\/review\/submissions\/\d+\/submit$/;
const draftRoutePattern = '**/api/v1/review/submissions/drafts';

function writeKind(request: Request): 'draft' | 'submit' | null {
  if (request.method() !== 'POST') return null;
  const pathname = new URL(request.url()).pathname;
  if (pathname === draftPath) return 'draft';
  if (submitPath.test(pathname)) return 'submit';
  return null;
}

function monitorWrites(page: Page): WriteMonitor {
  const draftRequests: Request[] = [];
  const draftResponses: Response[] = [];
  const submitRequests: Request[] = [];
  const submitResponses: Response[] = [];
  const failedRequests: Request[] = [];
  const pendingRequests = new Set<Request>();
  const serverErrors: Response[] = [];
  const onRequest = (request: Request) => {
    const kind = writeKind(request);
    if (kind === null) return;
    pendingRequests.add(request);
    if (kind === 'draft') draftRequests.push(request);
    if (kind === 'submit') submitRequests.push(request);
  };
  const onResponse = (response: Response) => {
    const request = response.request();
    const kind = writeKind(request);
    if (kind === null) return;
    if (kind === 'draft') draftResponses.push(response);
    if (kind === 'submit') submitResponses.push(response);
    if (response.status() >= 500) serverErrors.push(response);
  };
  const onRequestFinished = (request: Request) => {
    if (writeKind(request) !== null) pendingRequests.delete(request);
  };
  const onRequestFailed = (request: Request) => {
    if (writeKind(request) === null) return;
    pendingRequests.delete(request);
    failedRequests.push(request);
  };
  page.on('request', onRequest);
  page.on('response', onResponse);
  page.on('requestfinished', onRequestFinished);
  page.on('requestfailed', onRequestFailed);
  return {
    draftRequests,
    draftResponses,
    submitRequests,
    submitResponses,
    failedRequests,
    pendingRequests,
    serverErrors,
    stop: () => {
      page.off('request', onRequest);
      page.off('response', onResponse);
      page.off('requestfinished', onRequestFinished);
      page.off('requestfailed', onRequestFailed);
    },
  };
}

function writeTrafficCounts(monitor: WriteMonitor) {
  return {
    draftRequests: monitor.draftRequests.length,
    draftResponses: monitor.draftResponses.length,
    submitRequests: monitor.submitRequests.length,
    submitResponses: monitor.submitResponses.length,
    failedRequests: monitor.failedRequests.length,
    pendingRequests: monitor.pendingRequests.size,
    serverErrors: monitor.serverErrors.length,
  };
}

async function expectWriteTrafficToStayQuiet(monitors: WriteMonitor[]) {
  await expect.poll(
    () => monitors.map(({ pendingRequests }) => pendingRequests.size),
    { message: 'All upload writes should settle before the quiet window starts' },
  ).toEqual([0, 0]);
  const settledCounts = monitors.map(writeTrafficCounts);
  await new Promise((resolve) => setTimeout(resolve, 750));
  expect(
    monitors.map(writeTrafficCounts),
    'No late upload request, response or failure should appear during the quiet window',
  ).toEqual(settledCounts);
}

async function fillUpload(page: Page, pluginName: string, description: string) {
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
  const previewBody = await previewResponse.text();
  expect(previewResponse.status(), previewBody).toBe(200);
  await expect(page.getByText('仓库信息已读取')).toBeVisible();
  return JSON.parse(previewBody) as {
    submitted_ref: string;
    resolved_commit: string;
    commit_url: string;
  };
}

function readAlicePersistenceIds(): PersistenceBaseline {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submissions = database.prepare(`
      SELECT submission.id
      FROM plugin_submissions AS submission
      JOIN users AS author ON author.id = submission.author_id
      WHERE author.username = 'alice'
      ORDER BY submission.id
    `).all() as Array<{ id: number }>;
    const events = database.prepare(`
      SELECT event.id
      FROM plugin_review_events AS event
      JOIN plugin_submissions AS submission ON submission.id = event.submission_id
      JOIN users AS author ON author.id = submission.author_id
      WHERE author.username = 'alice'
      ORDER BY event.id
    `).all() as Array<{ id: number }>;
    return {
      submissionIds: submissions.map(({ id }) => id),
      eventIds: events.map(({ id }) => id),
    };
  } finally {
    database.close();
  }
}

function readPersistedResult(
  pluginName: string,
  baseline: PersistenceBaseline,
) {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submissions = database.prepare(`
      SELECT
        submission.id,
        submission.status,
        submission.current_snapshot_id
      FROM plugin_submissions AS submission
      WHERE submission.id IN (
        SELECT DISTINCT snapshot.submission_id
        FROM plugin_submission_snapshots AS snapshot
        WHERE snapshot.plugin_name = ?
          AND lower(snapshot.repo_url) = lower(?)
      )
      ORDER BY submission.id
    `).all(pluginName, repositoryUrl) as PersistedSubmission[];

    const snapshots = database.prepare(`
      SELECT id, submission_id, revision_number, resolved_commit
      FROM plugin_submission_snapshots
      WHERE plugin_name = ?
        AND lower(repo_url) = lower(?)
      ORDER BY submission_id, revision_number
    `).all(pluginName, repositoryUrl) as PersistedSnapshot[];
    const events = database.prepare(`
      SELECT event.id, event.submission_id, event.event_type
      FROM plugin_review_events AS event
      WHERE event.submission_id IN (
        SELECT DISTINCT snapshot.submission_id
        FROM plugin_submission_snapshots AS snapshot
        WHERE snapshot.plugin_name = ?
          AND lower(snapshot.repo_url) = lower(?)
      )
      ORDER BY event.id
    `).all(pluginName, repositoryUrl) as PersistedEvent[];

    const currentAliceIds = readAlicePersistenceIds();
    const baselineSubmissionIds = new Set(baseline.submissionIds);
    const baselineEventIds = new Set(baseline.eventIds);

    return {
      submissions,
      snapshots,
      events,
      newAliceSubmissionIds: currentAliceIds.submissionIds.filter(
        (id) => !baselineSubmissionIds.has(id),
      ),
      newAliceEventIds: currentAliceIds.eventIds.filter(
        (id) => !baselineEventIds.has(id),
      ),
    };
  } finally {
    database.close();
  }
}

test('two tabs submitting the same repository converge on one recoverable application', async ({ page }) => {
  test.setTimeout(90_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Two-tab upload ${unique}`;
  const description = `Two real browser tabs race the same repository and commit (${unique}).`;

  await loginThroughOry(page, alice, '/upload');
  const secondPage = await page.context().newPage();
  await secondPage.goto('/#/upload');
  await expect(secondPage.getByRole('heading', { name: '提交插件申请' })).toBeVisible();

  const [firstPreview, secondPreview] = await Promise.all([
    fillUpload(page, pluginName, description),
    fillUpload(secondPage, pluginName, description),
  ]);
  expect(firstPreview.resolved_commit).toMatch(/^[0-9a-f]{40}$/);
  expect(secondPreview).toEqual(firstPreview);
  const persistenceBaseline = readAlicePersistenceIds();

  const monitors = [monitorWrites(page), monitorWrites(secondPage)];
  const context = page.context();
  let draftArrivals = 0;
  let resolveDraftGate!: () => void;
  let draftGateReleased = false;
  const draftGate = new Promise<void>((resolve) => {
    resolveDraftGate = resolve;
  });
  const releaseDraftGate = () => {
    if (draftGateReleased) return;
    draftGateReleased = true;
    resolveDraftGate();
  };
  const holdDraftUntilBothArrive = async (route: Route) => {
    draftArrivals += 1;
    await draftGate;
    await route.continue();
  };
  await context.route(draftRoutePattern, holdDraftUntilBothArrive);
  try {
    const submitButtons = [
      page.getByRole('button', { name: '提交审核申请' }),
      secondPage.getByRole('button', { name: '提交审核申请' }),
    ];
    const clicks = submitButtons.map((button) => button.click());
    await expect.poll(
      () => draftArrivals,
      { message: 'Both real draft requests should overlap at the transparent gate' },
    ).toBe(2);
    expect(monitors.map(({ draftRequests }) => draftRequests.length)).toEqual([1, 1]);
    releaseDraftGate();
    await Promise.all(clicks);

    await expect.poll(
      () => monitors.map(({ draftResponses }) => draftResponses.length),
      { message: 'Each real tab should finish its draft request' },
    ).toEqual([1, 1]);

    const draftStatuses = monitors.map(({ draftResponses }) => draftResponses[0].status());
    expect(draftStatuses.slice().sort((left, right) => left - right)).toEqual([201, 409]);
    const winnerIndex = draftStatuses.indexOf(201);
    const conflictIndex = draftStatuses.indexOf(409);
    const pages = [page, secondPage];
    const winnerPage = pages[winnerIndex];
    const conflictPage = pages[conflictIndex];

    const winningDraftBody = await monitors[winnerIndex].draftResponses[0].text();
    const winningDraft = JSON.parse(winningDraftBody) as Submission;
    expect(winningDraft).toMatchObject({
      status: 'draft',
      current_snapshot: {
        repo_url: repositoryUrl,
        resolved_commit: firstPreview.resolved_commit,
        plugin_name: pluginName,
        plugin_slug: 'yunwan_test',
      },
    });

    const conflictBody = await monitors[conflictIndex].draftResponses[0].text();
    expect(JSON.parse(conflictBody)).toMatchObject({
      detail: {
        code: 'open_submission_exists',
        submission_id: winningDraft.id,
      },
    });

    await expect.poll(
      () => monitors[winnerIndex].submitResponses.length,
      { message: 'The tab that created the draft should submit it exactly once' },
    ).toBe(1);
    const winningSubmitResponse = monitors[winnerIndex].submitResponses[0];
    const winningSubmitBody = await winningSubmitResponse.text();
    expect(winningSubmitResponse.status(), winningSubmitBody).toBe(200);
    const submitted = JSON.parse(winningSubmitBody) as Submission;
    expect(submitted).toMatchObject({
      id: winningDraft.id,
      status: 'submitted',
      current_snapshot_id: winningDraft.current_snapshot_id,
      current_snapshot: {
        resolved_commit: firstPreview.resolved_commit,
      },
    });

    await expect(winnerPage).toHaveURL(new RegExp(`#/my/plugins\\?submission=${submitted.id}$`));
    const winnerDialog = winnerPage.getByRole('dialog', { name: pluginName });
    await expect(winnerDialog).toBeVisible();
    await expect(winnerDialog.getByText(`申请 #${submitted.id} · Revision 1`)).toBeVisible();

    const recoveryLink = conflictPage.getByRole('link', { name: '打开已有申请并提交更新' });
    await expect(recoveryLink).toBeVisible();
    await expect(submitButtons[conflictIndex]).toBeEnabled();
    await expect(submitButtons[conflictIndex]).toHaveText(/提交审核申请/);
    expect(monitors[conflictIndex].submitResponses).toHaveLength(0);

    await recoveryLink.click();
    await expect(conflictPage).toHaveURL(new RegExp(`#/my/plugins\\?submission=${submitted.id}$`));
    const recoveredDialog = conflictPage.getByRole('dialog', { name: pluginName });
    await expect(recoveredDialog).toBeVisible();
    await expect(recoveredDialog.getByText(`申请 #${submitted.id} · Revision 1`)).toBeVisible();

    const mine = await apiJson<Paginated<Submission>>(
      conflictPage,
      'GET',
      `/review/submissions/mine?q=${encodeURIComponent(pluginName)}&page_size=100`,
    );
    const matches = mine.items.filter((submission) => (
      submission.current_snapshot?.plugin_name === pluginName
      && submission.current_snapshot.repo_url === repositoryUrl
    ));
    expect(matches).toHaveLength(1);
    expect(matches[0]).toMatchObject({
      id: submitted.id,
      status: 'submitted',
      current_snapshot_id: submitted.current_snapshot_id,
      current_snapshot: {
        revision_number: 1,
        resolved_commit: firstPreview.resolved_commit,
      },
    });

    const detail = await apiJson<SubmissionDetail>(
      conflictPage,
      'GET',
      `/review/submissions/${submitted.id}`,
    );
    expect(detail.snapshots).toHaveLength(1);
    expect(detail.snapshots[0]).toMatchObject({
      id: submitted.current_snapshot_id,
      revision_number: 1,
      resolved_commit: firstPreview.resolved_commit,
    });
    expect(detail.events.map(({ event_type: eventType }) => eventType)).toEqual([
      'draft_created',
      'submitted',
    ]);

    const persisted = readPersistedResult(pluginName, persistenceBaseline);
    expect([...new Set(persisted.snapshots.map(({ submission_id: id }) => id))]).toEqual([
      submitted.id,
    ]);
    expect(persisted.submissions).toHaveLength(1);
    expect(persisted.submissions[0]).toMatchObject({
      id: submitted.id,
      current_snapshot_id: submitted.current_snapshot_id,
    });
    expect(persisted.submissions[0].status.toLowerCase()).toBe('submitted');
    expect(persisted.snapshots).toEqual([{
      id: submitted.current_snapshot_id,
      submission_id: submitted.id,
      revision_number: 1,
      resolved_commit: firstPreview.resolved_commit,
    }]);
    expect(persisted.events.map(({ submission_id: submissionId }) => submissionId)).toEqual([
      submitted.id,
      submitted.id,
    ]);
    expect(persisted.newAliceSubmissionIds).toEqual([submitted.id]);
    expect(persisted.newAliceEventIds).toEqual(
      persisted.events.map(({ id }) => id),
    );
    expect(persisted.events.map(({ event_type: eventType }) => eventType.toLowerCase())).toEqual([
      'draft_created',
      'submitted',
    ]);

    await test.step('upload write traffic stays quiet after both tabs recover', async () => {
      await expectWriteTrafficToStayQuiet(monitors);
      expect(monitors.map(({ draftRequests }) => draftRequests.length)).toEqual([1, 1]);
      expect(monitors.map(({ draftResponses }) => draftResponses.length)).toEqual([1, 1]);
      expect(monitors[winnerIndex].submitRequests).toHaveLength(1);
      expect(monitors[winnerIndex].submitResponses).toHaveLength(1);
      expect(monitors[conflictIndex].submitRequests).toHaveLength(0);
      expect(monitors[conflictIndex].submitResponses).toHaveLength(0);
      expect(monitors.flatMap(({ failedRequests }) => failedRequests)).toHaveLength(0);
      expect(monitors.flatMap(({ serverErrors }) => serverErrors)).toHaveLength(0);
      expect(monitors.map(({ pendingRequests }) => pendingRequests.size)).toEqual([0, 0]);
    });
  } finally {
    releaseDraftGate();
    await context.unroute(draftRoutePattern, holdDraftUntilBothArrive);
    monitors.forEach(({ stop }) => stop());
  }
});
