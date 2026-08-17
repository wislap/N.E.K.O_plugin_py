import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, type Page, type Request, test } from '@playwright/test';

import {
  apiJson,
  ensurePluginAdminReviewer,
  type LoginCredentials,
  loginThroughOry,
  marketToken,
  runOneReviewJob,
} from './market-auth-helpers';

type SubmissionSnapshot = {
  id: number;
  plugin_name: string;
  plugin_slug: string;
};

type ReviewCase = {
  id: number;
  status: 'open' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
};

type ReviewEvent = {
  event_type: string;
  case_id: number | null;
};

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
  current_snapshot: SubmissionSnapshot | null;
  review_cases?: ReviewCase[];
  events?: ReviewEvent[];
};

type ReviewApprovalGate = {
  status: 'waiting' | 'ready' | 'blocked' | 'attention';
  can_approve: boolean;
  blockers: Array<{ code: string; message: string }>;
};

type Notification = {
  id: number;
  title: string;
  target_url: string | null;
};

type PersistedSubmission = {
  id: number;
  status: string;
  decision: string;
  plugin_id: number;
  current_review_case_id: number;
};

type PersistedReviewCase = {
  id: number;
  status: string;
  decision: string;
};

type PersistedPlugin = {
  id: number;
  name: string;
  slug: string;
  status: string;
};

type PersistedEvent = {
  event_type: string;
  case_id: number | null;
};

type PersistedNotification = {
  title: string;
  target_url: string;
  dedupe_key: string;
};

const accounts = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/zhaijiunknow/n.e.k.o_plugin_dg_lab_hub';
const reviewCommit = '61598327b59825fb0cfca8ee5f6da7b467065c80';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');

async function submitWithBoundedGitHubRetry(page: Page, submissionId: number) {
  let lastStatus = 0;
  let lastBody = '';
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    const response = await page.context().request.post(
      `${API_BASE_URL}/review/submissions/${submissionId}/submit`,
      {
        headers: { authorization: `Bearer ${await marketToken(page)}` },
        data: { note: 'Prepare the lost-approval-response E2E review.' },
      },
    );
    lastStatus = response.status();
    lastBody = await response.text();
    if (lastStatus === 200) return JSON.parse(lastBody) as Submission;
    if (lastStatus !== 400 || !lastBody.includes('GitHub commit 解析暂时失败')) break;
    test.info().annotations.push({
      type: 'github-network-retry',
      description: `submit attempt ${attempt} hit a transient GitHub resolution failure`,
    });
    if (attempt < 3) await new Promise((resolve) => setTimeout(resolve, attempt * 500));
  }
  expect(lastStatus, `submit response: ${lastBody}`).toBe(200);
  throw new Error('unreachable');
}

function readPersistedApproval(submissionId: number, caseId: number) {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submissions = database.prepare(`
      SELECT id, status, decision, plugin_id, current_review_case_id
      FROM plugin_submissions
      WHERE id = ?
    `).all(submissionId) as PersistedSubmission[];
    const reviewCases = database.prepare(`
      SELECT id, status, decision
      FROM plugin_review_cases
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as PersistedReviewCase[];
    const plugins = database.prepare(`
      SELECT plugin.id, plugin.name, plugin.slug, plugin.status
      FROM plugins AS plugin
      JOIN plugin_submissions AS submission ON submission.plugin_id = plugin.id
      WHERE submission.id = ?
    `).all(submissionId) as PersistedPlugin[];
    const events = database.prepare(`
      SELECT event_type, case_id
      FROM plugin_review_events
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as PersistedEvent[];
    const notifications = database.prepare(`
      SELECT notification.title, notification.target_url, notification.dedupe_key
      FROM notifications AS notification
      JOIN plugin_submissions AS submission ON submission.author_id = notification.user_id
      WHERE submission.id = ?
        AND notification.dedupe_key IN (?, ?)
      ORDER BY notification.id
    `).all(
      submissionId,
      `review:${submissionId}:case:${caseId}:started`,
      `review:${submissionId}:case:${caseId}:approved`,
    ) as PersistedNotification[];
    const integrity = database.prepare('PRAGMA integrity_check').get() as { integrity_check: string };
    const foreignKeyViolations = database.prepare('PRAGMA foreign_key_check').all();
    return {
      submissions,
      reviewCases,
      plugins,
      events,
      notifications,
      integrity: integrity.integrity_check,
      foreignKeyViolations,
    };
  } finally {
    database.close();
  }
}

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'ignoreErrors' });
});

test('an approval remains recoverable when the browser loses its successful response', async ({ browser, page }) => {
  test.setTimeout(150_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Approval response recovery ${unique}`;

  await loginThroughOry(page, accounts.alice, '/my/plugins');
  const draft = await apiJson<Submission>(
    page,
    'POST',
    '/review/submissions/drafts',
    {
      repo_url: repositoryUrl,
      plugin_name: pluginName,
      plugin_slug: 'dg_lab_hub',
      description: `Approval unknown-result recovery fixture ${unique}.`,
      short_description: 'Lost approval response recovery.',
      zone_slug: 'function',
      tags: ['E2E'],
      submitted_ref: reviewCommit,
      resolved_commit: reviewCommit,
      commit_url: `${repositoryUrl}/commit/${reviewCommit}`,
      metadata: { source: 'approval_network_recovery_e2e' },
    },
    201,
  );
  expect(draft).toMatchObject({ status: 'draft', decision: null });
  const submitted = await submitWithBoundedGitHubRetry(page, draft.id);
  expect(submitted).toMatchObject({ id: draft.id, status: 'submitted', decision: null });
  expect(submitted.current_snapshot_id).toBeTruthy();

  await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
  const reviewerContext = await browser.newContext();
  const reviewerPage = await reviewerContext.newPage();
  try {
    await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
    const started = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/start`,
      { note: 'Prepare a real approval for browser response-loss recovery.' },
    );
    expect(started).toMatchObject({ status: 'in_review', decision: null });
    const caseId = started.current_review_case_id;
    expect(caseId).toBeTruthy();

    await apiJson(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/snapshots/${submitted.current_snapshot_id}/checks/plugin.verify/jobs`,
      undefined,
      202,
    );
    runOneReviewJob('playwright-approval-network-recovery');
    const gate = await apiJson<ReviewApprovalGate>(
      reviewerPage,
      'GET',
      `/admin/review/submissions/${submitted.id}/approval-gate`,
    );
    expect(gate).toMatchObject({ status: 'ready', can_approve: true, blockers: [] });

    await reviewerPage.goto(`/#/admin/review/workspace?submission=${submitted.id}`);
    await expect(reviewerPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
    await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();
    const approveButton = reviewerPage.getByRole('button', { name: '通过', exact: true });
    await expect(approveButton).toBeEnabled();
    await reviewerPage.getByPlaceholder('审核结论摘要…').fill(
      'Approve once even when the browser cannot observe the committed response.',
    );

    const approvePath = `/api/v1/admin/review/cases/${caseId}/approve`;
    const approveRoute = `**${approvePath}`;
    let approveRequestCount = 0;
    let failedApproveRequestCount = 0;
    let interceptedApproveCount = 0;
    const countApproveRequest = (request: Request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === approvePath) {
        approveRequestCount += 1;
      }
    };
    const countFailedApproveRequest = (request: Request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === approvePath) {
        failedApproveRequestCount += 1;
      }
    };
    reviewerPage.on('request', countApproveRequest);
    reviewerPage.on('requestfailed', countFailedApproveRequest);

    let resolveCommitted!: (submission: Submission) => void;
    let rejectCommitted!: (error: unknown) => void;
    const committedApprovalPromise = new Promise<Submission>((resolve, reject) => {
      resolveCommitted = resolve;
      rejectCommitted = reject;
    });
    await reviewerPage.route(approveRoute, async (route) => {
      interceptedApproveCount += 1;
      if (interceptedApproveCount > 1) {
        await route.continue();
        return;
      }
      try {
        const backendResponse = await route.fetch();
        const body = await backendResponse.text();
        if (backendResponse.status() !== 200) {
          await route.fulfill({ response: backendResponse, body });
          rejectCommitted(new Error(`real approve returned ${backendResponse.status()}: ${body}`));
          return;
        }
        const approved = JSON.parse(body) as Submission;
        await route.abort('connectionreset');
        resolveCommitted(approved);
      } catch (error) {
        rejectCommitted(error);
        await route.abort('failed').catch(() => undefined);
      }
    });

    const lostRequestPromise = reviewerPage.waitForEvent('requestfailed', {
      predicate: (request) => (
        request.method() === 'POST' && new URL(request.url()).pathname === approvePath
      ),
    });
    await approveButton.click();
    const [committed] = await Promise.all([committedApprovalPromise, lostRequestPromise]);
    expect(committed).toMatchObject({
      id: submitted.id,
      status: 'closed',
      decision: 'approved',
    });
    expect(committed.plugin_id).toBeTruthy();

    await expect(reviewerPage.getByText('审核操作没有成功，请检查权限或后端日志。')).toBeVisible();
    await expect(approveButton).toBeEnabled();

    const replayResponsePromise = reviewerPage.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === approvePath
    ));
    await approveButton.click();
    const replayResponse = await replayResponsePromise;
    const replayBody = await replayResponse.text();
    expect(replayResponse.status(), replayBody).toBe(409);
    expect(replayBody).toContain('审核案件已关闭');

    const recoveredDetailPromise = reviewerPage.waitForResponse((response) => (
      response.request().method() === 'GET'
      && new URL(response.url()).pathname === `/api/v1/admin/review/submissions/${submitted.id}`
    ));
    await reviewerPage.getByRole('button', { name: '同步' }).click();
    const recoveredDetailResponse = await recoveredDetailPromise;
    const recoveredDetailBody = await recoveredDetailResponse.text();
    expect(recoveredDetailResponse.status(), recoveredDetailBody).toBe(200);
    expect(JSON.parse(recoveredDetailBody)).toMatchObject({
      id: submitted.id,
      status: 'closed',
      decision: 'approved',
      plugin_id: committed.plugin_id,
    });
    await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();
    await expect(reviewerPage.getByText('已关闭', { exact: true }).first()).toBeVisible();

    await reviewerPage.reload();
    await expect(reviewerPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
    await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();
    await expect(reviewerPage.getByText('已关闭', { exact: true }).first()).toBeVisible();

    await new Promise((resolve) => setTimeout(resolve, 750));
    expect(interceptedApproveCount).toBe(2);
    expect(approveRequestCount, 'Only the original action and one explicit UI replay are allowed').toBe(2);
    expect(failedApproveRequestCount, 'Only the committed response is intentionally lost').toBe(1);

    const apiDetail = await apiJson<Submission>(
      reviewerPage,
      'GET',
      `/admin/review/submissions/${submitted.id}`,
    );
    expect(apiDetail).toMatchObject({
      id: submitted.id,
      status: 'closed',
      decision: 'approved',
      plugin_id: committed.plugin_id,
      current_review_case_id: caseId,
    });
    expect(apiDetail.review_cases).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: caseId, status: 'closed', decision: 'approved' }),
    ]));
    expect(apiDetail.events?.filter(({ event_type: eventType }) => eventType === 'approved')).toEqual([
      expect.objectContaining({ event_type: 'approved', case_id: caseId }),
    ]);

    const authorNotifications = await apiJson<Notification[]>(page, 'GET', '/notifications');
    const reviewNotifications = authorNotifications.filter((notification) => (
      notification.target_url === `/my/plugins?submission=${submitted.id}&section=overview`
      && ['插件申请已开始审核', '插件申请已通过'].includes(notification.title)
    ));
    expect(reviewNotifications.map(({ title }) => title).sort()).toEqual([
      '插件申请已开始审核',
      '插件申请已通过',
    ]);

    const persisted = readPersistedApproval(submitted.id, caseId as number);
    expect(persisted.integrity).toBe('ok');
    expect(persisted.foreignKeyViolations).toEqual([]);
    expect(persisted.submissions).toEqual([expect.objectContaining({
      id: submitted.id,
      plugin_id: committed.plugin_id,
      current_review_case_id: caseId,
    })]);
    expect(persisted.submissions[0].status.toLowerCase()).toBe('closed');
    expect(persisted.submissions[0].decision.toLowerCase()).toBe('approved');
    expect(persisted.reviewCases).toEqual([expect.objectContaining({ id: caseId })]);
    expect(persisted.reviewCases[0].status.toLowerCase()).toBe('closed');
    expect(persisted.reviewCases[0].decision.toLowerCase()).toBe('approved');
    expect(persisted.plugins).toEqual([expect.objectContaining({
      id: committed.plugin_id,
      name: pluginName,
      slug: 'dg_lab_hub',
    })]);
    expect(persisted.plugins[0].status.toLowerCase()).toBe('approved');
    expect(persisted.events.filter(({ event_type: eventType }) => (
      eventType.toLowerCase() === 'approved'
    ))).toEqual([expect.objectContaining({ case_id: caseId })]);
    expect(persisted.notifications).toEqual([
      expect.objectContaining({
        title: '插件申请已开始审核',
        dedupe_key: `review:${submitted.id}:case:${caseId}:started`,
      }),
      expect.objectContaining({
        title: '插件申请已通过',
        dedupe_key: `review:${submitted.id}:case:${caseId}:approved`,
      }),
    ]);
  } finally {
    await reviewerContext.close();
  }
});
