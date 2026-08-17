import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  expect,
  type BrowserContext,
  type Page,
  type Request,
  type Response,
  test,
} from '@playwright/test';

import {
  apiJson,
  ensurePluginAdminReviewer,
  type LoginCredentials,
  loginThroughOry,
  marketToken,
} from './market-auth-helpers';

type SubmissionSnapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  submitted_ref: string | null;
  resolved_commit: string | null;
  plugin_name: string;
  plugin_slug: string;
  description: string | null;
};

type ReviewCase = {
  id: number;
  snapshot_id: number;
  status: 'open' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
};

type ReviewEvent = {
  id: number;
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
  snapshots?: SubmissionSnapshot[];
  review_cases?: ReviewCase[];
  events?: ReviewEvent[];
};

type SubmissionWorkspace = {
  submission: Submission;
  overview: {
    current_revision: number;
    next_actor: string;
    action_count: number;
  };
  automated_review: {
    matrix: {
      snapshot_id: number;
      commit_sha: string;
      checks: Array<{ check_id: string; conclusion: string | null }>;
    } | null;
  };
  revisions: Array<{
    snapshot: SubmissionSnapshot;
    review_status: 'open' | 'closed' | null;
    decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
  }>;
  activity: {
    groups: Array<{
      items: Array<{ kind: string; source_id: number; metadata: Record<string, unknown> }>;
    }>;
  };
};

type TimelineItem = {
  kind: string;
  source_id: number;
  metadata: Record<string, unknown>;
};

type Notification = {
  id: number;
  title: string;
  target_url: string | null;
};

type RevisionRequestLedgerEntry = {
  body: unknown;
  responseStatuses: number[];
  finished: boolean;
  failed: boolean;
};

type PersistedAudit = {
  submission: Array<{
    id: number;
    status: string;
    decision: string | null;
    plugin_id: number | null;
    current_snapshot_id: number;
    current_review_case_id: number;
  }>;
  snapshots: Array<{
    id: number;
    revision_number: number;
    resolved_commit: string;
    description: string;
  }>;
  reviewCases: Array<{
    id: number;
    snapshot_id: number;
    status: string;
    decision: string | null;
  }>;
  events: Array<{
    id: number;
    event_type: string;
    case_id: number | null;
  }>;
  reviewJobs: Array<{
    snapshot_id: number;
    status: string;
  }>;
  plugins: Array<{
    id: number;
    slug: string;
    repo_url: string | null;
  }>;
  notifications: Array<{
    id: number;
    title: string;
    target_url: string | null;
    dedupe_key: string;
  }>;
  integrity: string;
  foreignKeyViolations: unknown[];
};

const accounts = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/xxynet/n.e.k.o_plugin_store_search';
const repositoryCommit = '6e730e2cec11c3be6533740c4eae6f6aa0471c66';
const pluginSlug = 'store_search';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');

async function submitWithBoundedGithubRetry(page: Page, submissionId: number) {
  let lastStatus = 0;
  let lastBody = '';
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    const response = await page.context().request.post(
      `${API_BASE_URL}/review/submissions/${submissionId}/submit`,
      {
        headers: { authorization: `Bearer ${await marketToken(page)}` },
        data: { note: 'Submit Revision 1 before exercising Revision response recovery.' },
      },
    );
    lastStatus = response.status();
    lastBody = await response.text();
    if (lastStatus === 200) return JSON.parse(lastBody) as Submission;
    if (lastStatus !== 400 || !lastBody.includes('GitHub commit 解析暂时失败')) break;
    test.info().annotations.push({
      type: 'github-network-retry',
      description: `submit attempt ${attempt} hit a transient GitHub commit resolution failure`,
    });
    if (attempt < 3) await new Promise((resolve) => setTimeout(resolve, attempt * 500));
  }
  expect(lastStatus, `submit response: ${lastBody}`).toBe(200);
  throw new Error('unreachable');
}

async function runBestEffortWithin(action: () => Promise<unknown>, timeoutMs = 2_000) {
  await Promise.race([
    action().then(() => undefined).catch(() => undefined),
    new Promise<void>((resolve) => setTimeout(resolve, timeoutMs)),
  ]);
}

function readPersistedAudit(
  submissionId: number,
  expectedPluginSlug: string,
  expectedRepositoryUrl: string,
): PersistedAudit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submission = database.prepare(`
      SELECT id, status, decision, plugin_id, current_snapshot_id, current_review_case_id
      FROM plugin_submissions
      WHERE id = ?
    `).all(submissionId) as PersistedAudit['submission'];
    const snapshots = database.prepare(`
      SELECT id, revision_number, resolved_commit, description
      FROM plugin_submission_snapshots
      WHERE submission_id = ?
      ORDER BY revision_number
    `).all(submissionId) as PersistedAudit['snapshots'];
    const reviewCases = database.prepare(`
      SELECT id, snapshot_id, status, decision
      FROM plugin_review_cases
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as PersistedAudit['reviewCases'];
    const events = database.prepare(`
      SELECT id, event_type, case_id
      FROM plugin_review_events
      WHERE submission_id = ?
      ORDER BY id
    `).all(submissionId) as PersistedAudit['events'];
    const reviewJobs = database.prepare(`
      SELECT job.snapshot_id, job.status
      FROM plugin_review_jobs AS job
      JOIN plugin_submission_snapshots AS snapshot ON snapshot.id = job.snapshot_id
      WHERE snapshot.submission_id = ?
      ORDER BY job.id
    `).all(submissionId) as PersistedAudit['reviewJobs'];
    const plugins = database.prepare(`
      SELECT id, slug, repo_url
      FROM plugins
      WHERE slug = ? OR repo_url = ?
      ORDER BY id
    `).all(expectedPluginSlug, expectedRepositoryUrl) as PersistedAudit['plugins'];
    const notifications = database.prepare(`
      SELECT notification.id, notification.title, notification.target_url,
             notification.dedupe_key
      FROM notifications AS notification
      JOIN plugin_submissions AS submission ON submission.author_id = notification.user_id
      WHERE submission.id = ?
        AND notification.dedupe_key LIKE ?
      ORDER BY notification.id
    `).all(submissionId, `review:${submissionId}:%`) as PersistedAudit['notifications'];
    const integrity = database.prepare('PRAGMA integrity_check').get() as {
      integrity_check: string;
    };
    const foreignKeyViolations = database.prepare('PRAGMA foreign_key_check').all();
    return {
      submission,
      snapshots,
      reviewCases,
      events,
      reviewJobs,
      plugins,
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

test('a lost Revision 2 response converges before the next review case starts', async ({
  browser,
  page,
}) => {
  test.setTimeout(120_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Revision response recovery ${unique}`;
  const revisionDescription = `Revision 2 committed before its response was lost (${unique}).`;
  let draft: Submission | null = null;
  let reviewerContext: BrowserContext | null = null;
  let revisionPath: string | null = null;
  let revisionRoute: string | null = null;
  let revisionRouteInstalled = false;
  let revisionListenersAttached = false;
  let cleanupVerified = false;
  let authorToken: string | null = null;
  let pendingRevisionRequests = 0;
  const revisionLedger: RevisionRequestLedgerEntry[] = [];
  const revisionLedgerByRequest = new Map<Request, RevisionRequestLedgerEntry>();
  const isRevisionPost = (browserRequest: Request) => (
    revisionPath !== null
    && browserRequest.method() === 'POST'
    && new URL(browserRequest.url()).pathname === revisionPath
  );
  const onRevisionRequest = (browserRequest: Request) => {
    if (!isRevisionPost(browserRequest)) return;
    const entry: RevisionRequestLedgerEntry = {
      body: browserRequest.postDataJSON(),
      responseStatuses: [],
      finished: false,
      failed: false,
    };
    revisionLedger.push(entry);
    revisionLedgerByRequest.set(browserRequest, entry);
    pendingRevisionRequests += 1;
  };
  const onRevisionResponse = (browserResponse: Response) => {
    const entry = revisionLedgerByRequest.get(browserResponse.request());
    if (entry) entry.responseStatuses.push(browserResponse.status());
  };
  const finishRevisionRequest = (browserRequest: Request, failed: boolean) => {
    const entry = revisionLedgerByRequest.get(browserRequest);
    if (!entry || entry.finished || entry.failed) return;
    entry.failed = failed;
    entry.finished = !failed;
    pendingRevisionRequests -= 1;
  };
  const onRevisionRequestFinished = (browserRequest: Request) => {
    finishRevisionRequest(browserRequest, false);
  };
  const onRevisionRequestFailed = (browserRequest: Request) => {
    finishRevisionRequest(browserRequest, true);
  };
  const revisionLedgerSnapshot = () => JSON.stringify({
    pending: pendingRevisionRequests,
    entries: revisionLedger,
  });

  try {
    await loginThroughOry(page, accounts.alice, '/my/plugins');
    authorToken = await marketToken(page);
    draft = await apiJson<Submission>(
      page,
      'POST',
      '/review/submissions/drafts',
      {
        repo_url: repositoryUrl,
        plugin_name: pluginName,
        plugin_slug: pluginSlug,
        description: `Revision 1 baseline for ${unique}.`,
        short_description: 'Revision response-loss recovery E2E.',
        zone_slug: 'function',
        tags: ['E2E'],
        submitted_ref: repositoryCommit,
        resolved_commit: repositoryCommit,
        commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
        license_name: 'MIT',
        metadata: { source: 'revision_response_recovery_e2e' },
      },
      201,
    );
    const submitted = await submitWithBoundedGithubRetry(page, draft.id);
    expect(submitted).toMatchObject({ status: 'submitted', decision: null });
    expect(submitted.current_snapshot).toMatchObject({
      revision_number: 1,
      resolved_commit: repositoryCommit,
    });
    const revision1Id = submitted.current_snapshot_id as number;

    await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
    reviewerContext = await browser.newContext();
    const reviewerPage = await reviewerContext.newPage();
    await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
    const firstReview = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/start`,
      { note: 'Start review on Revision 1 before the author supersedes it.' },
    );
    const firstCaseId = firstReview.current_review_case_id as number;
    expect(firstReview.current_snapshot_id).toBe(revision1Id);
    const firstReviewDetail = await apiJson<Submission>(
      reviewerPage,
      'GET',
      `/admin/review/submissions/${submitted.id}`,
    );
    expect(firstReviewDetail.review_cases).toContainEqual(expect.objectContaining({
      id: firstCaseId,
      snapshot_id: revision1Id,
      status: 'open',
      decision: null,
    }));

    await page.goto(`/#/my/plugins?submission=${submitted.id}`);
    const submissionDialog = page.getByRole('dialog', { name: pluginName });
    await expect(submissionDialog).toBeVisible();
    await submissionDialog.locator('aside nav').getByRole('button', { name: /^历次稿件/ }).click();
    await submissionDialog.getByRole('button', { name: '提交新一稿', exact: true }).click();
    await submissionDialog.getByLabel('修复说明').fill(
      'Metadata-only Revision 2 must remain canonical after a lost browser response.',
    );
    await submissionDialog.getByText('同时更新简介或开源许可').click();
    await submissionDialog.getByLabel('插件简介').fill(revisionDescription);

    revisionPath = `/api/v1/review/submissions/${submitted.id}/revision`;
    revisionRoute = `**${revisionPath}`;
    let interceptedRevisionCount = 0;
    page.on('request', onRevisionRequest);
    page.on('response', onRevisionResponse);
    page.on('requestfinished', onRevisionRequestFinished);
    page.on('requestfailed', onRevisionRequestFailed);
    revisionListenersAttached = true;

    let resolveCommitted!: (submission: Submission) => void;
    let rejectCommitted!: (error: unknown) => void;
    const committedRevisionPromise = new Promise<Submission>((resolve, reject) => {
      resolveCommitted = resolve;
      rejectCommitted = reject;
    });
    await page.route(revisionRoute, async (route) => {
      interceptedRevisionCount += 1;
      if (interceptedRevisionCount > 1) {
        await route.continue();
        return;
      }
      try {
        const backendResponse = await route.fetch();
        const body = await backendResponse.text();
        if (backendResponse.status() !== 200) {
          await route.fulfill({ response: backendResponse, body });
          rejectCommitted(new Error(`real Revision returned ${backendResponse.status()}: ${body}`));
          return;
        }
        const committed = JSON.parse(body) as Submission;
        await route.abort('connectionreset');
        resolveCommitted(committed);
      } catch (error) {
        rejectCommitted(error);
        await route.abort('failed').catch(() => undefined);
      }
    });
    revisionRouteInstalled = true;

    const lostRequestPromise = page.waitForEvent('requestfailed', {
      predicate: isRevisionPost,
    });
    const revisionButton = submissionDialog.getByRole('button', {
      name: '确认提交新一稿',
      exact: true,
    });
    await revisionButton.click();
    const [committedRevision] = await Promise.all([
      committedRevisionPromise,
      lostRequestPromise,
    ]);
    expect(committedRevision).toMatchObject({
      id: submitted.id,
      status: 'submitted',
      decision: null,
      current_review_case_id: null,
      current_snapshot: {
        revision_number: 2,
        resolved_commit: repositoryCommit,
        description: revisionDescription,
      },
    });
    const revision2Id = committedRevision.current_snapshot_id as number;
    expect(revision2Id).not.toBe(revision1Id);
    await expect(submissionDialog.getByText(
      '没有收到提交结果。新一稿可能已经提交，请刷新确认；如果仍是旧稿，再重试。',
    )).toBeVisible();
    await expect(revisionButton).toBeEnabled();

    const retryResponsePromise = page.waitForResponse((response) => (
      isRevisionPost(response.request())
    ));
    await revisionButton.click();
    const retryResponse = await retryResponsePromise;
    const retryBody = await retryResponse.text();
    expect(retryResponse.status(), retryBody).toBe(409);
    expect(JSON.parse(retryBody)).toEqual({
      detail: '申请已更新，请刷新后重新提交 Revision',
    });
    await retryResponse.finished();
    await expect(submissionDialog.getByRole('heading', {
      name: '第 2 稿 · 正在审核',
      exact: true,
    })).toBeVisible();

    await expect.poll(() => pendingRevisionRequests).toBe(0);
    expect(interceptedRevisionCount).toBe(2);
    expect(revisionLedger).toHaveLength(2);
    const firstRevisionBody = revisionLedger[0]?.body;
    expect(revisionLedger.map(({ body }) => body)).toEqual([
      firstRevisionBody,
      firstRevisionBody,
    ]);
    expect((firstRevisionBody as Record<string, unknown>).base_snapshot_id).toBe(revision1Id);
    expect(revisionLedger.map(({ responseStatuses, finished, failed }) => ({
      responseStatuses,
      finished,
      failed,
    }))).toEqual([
      { responseStatuses: [], finished: false, failed: true },
      { responseStatuses: [409], finished: true, failed: false },
    ]);
    const quietRevisionLedgerSnapshot = revisionLedgerSnapshot();
    await new Promise((resolve) => setTimeout(resolve, 750));
    expect(revisionLedgerSnapshot()).toBe(quietRevisionLedgerSnapshot);

    const recoveredDetail = await apiJson<Submission>(
      page,
      'GET',
      `/review/submissions/${submitted.id}`,
    );
    expect(recoveredDetail).toMatchObject({
      status: 'submitted',
      decision: null,
      plugin_id: null,
      current_snapshot_id: revision2Id,
      current_review_case_id: null,
    });
    expect(recoveredDetail.snapshots?.map(({ id, revision_number: revision }) => ({
      id,
      revision,
    }))).toEqual([
      { id: revision1Id, revision: 1 },
      { id: revision2Id, revision: 2 },
    ]);
    expect(recoveredDetail.review_cases).toEqual([
      expect.objectContaining({
        id: firstCaseId,
        snapshot_id: revision1Id,
        status: 'closed',
        decision: 'superseded',
      }),
    ]);
    expect(recoveredDetail.events?.filter(({ event_type: eventType }) => (
      eventType === 'draft_updated'
    ))).toHaveLength(1);

    const recoveredWorkspace = await apiJson<SubmissionWorkspace>(
      page,
      'GET',
      `/review/submissions/${submitted.id}/workspace`,
    );
    expect(recoveredWorkspace.overview).toMatchObject({
      current_revision: 2,
      next_actor: 'reviewer',
      action_count: 0,
    });
    expect(recoveredWorkspace.revisions.map(({ snapshot }) => snapshot.id)).toEqual([
      revision2Id,
      revision1Id,
    ]);
    expect(recoveredWorkspace.automated_review.matrix).toMatchObject({
      snapshot_id: revision2Id,
      commit_sha: repositoryCommit,
    });

    const secondReview = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/start`,
      { note: 'Start the next review only after Revision 2 recovery converges.' },
    );
    const secondCaseId = secondReview.current_review_case_id as number;
    expect(secondCaseId).not.toBe(firstCaseId);
    expect(secondReview).toMatchObject({
      status: 'in_review',
      decision: null,
      plugin_id: null,
      current_snapshot_id: revision2Id,
      current_review_case_id: secondCaseId,
    });

    const finalDetail = await apiJson<Submission>(
      reviewerPage,
      'GET',
      `/admin/review/submissions/${submitted.id}`,
    );
    expect(finalDetail.snapshots).toHaveLength(2);
    expect(finalDetail.review_cases).toEqual([
      expect.objectContaining({
        id: firstCaseId,
        snapshot_id: revision1Id,
        status: 'closed',
        decision: 'superseded',
      }),
      expect.objectContaining({
        id: secondCaseId,
        snapshot_id: revision2Id,
        status: 'open',
        decision: null,
      }),
    ]);
    const finalApiEvents = (finalDetail.events ?? []).map(({
      id,
      event_type: eventType,
      case_id: caseId,
    }) => ({ id, event_type: eventType, case_id: caseId }));
    expect(finalApiEvents).toEqual([
      { id: expect.any(Number), event_type: 'draft_created', case_id: null },
      { id: expect.any(Number), event_type: 'submitted', case_id: null },
      { id: expect.any(Number), event_type: 'review_started', case_id: firstCaseId },
      { id: expect.any(Number), event_type: 'draft_updated', case_id: firstCaseId },
      { id: expect.any(Number), event_type: 'review_started', case_id: secondCaseId },
    ]);
    expect(new Set(finalApiEvents.map(({ id }) => id)).size).toBe(5);
    const reviewStartedEventIds = finalApiEvents
      .filter(({ event_type: eventType }) => eventType === 'review_started')
      .map(({ id }) => id);
    expect(reviewStartedEventIds).toHaveLength(2);

    const finalWorkspace = await apiJson<SubmissionWorkspace>(
      page,
      'GET',
      `/review/submissions/${submitted.id}/workspace`,
    );
    expect(finalWorkspace.submission).toMatchObject({
      status: 'in_review',
      current_snapshot_id: revision2Id,
      current_review_case_id: secondCaseId,
    });
    expect(finalWorkspace.overview.current_revision).toBe(2);
    expect(finalWorkspace.automated_review.matrix?.snapshot_id).toBe(revision2Id);
    const workspaceReviewStartedIds = finalWorkspace.activity.groups
      .flatMap(({ items }) => items)
      .filter(({ kind }) => kind === 'review_started')
      .map(({ source_id: sourceId }) => sourceId);
    expect(workspaceReviewStartedIds).toEqual([...reviewStartedEventIds].reverse());

    const timeline = await apiJson<TimelineItem[]>(
      page,
      'GET',
      `/review/submissions/${submitted.id}/timeline`,
    );
    expect(timeline.filter(({ kind }) => kind === 'revision_created')).toEqual([
      expect.objectContaining({
        metadata: expect.objectContaining({
          snapshot_id: revision2Id,
          revision_number: 2,
          previous_case_id: firstCaseId,
        }),
      }),
    ]);
    expect(timeline.filter(({ kind }) => kind === 'review_started').map((item) => (
      item.source_id
    ))).toEqual(reviewStartedEventIds);

    const notifications = await apiJson<Notification[]>(page, 'GET', '/notifications');
    const relevantNotifications = notifications.filter(({ target_url: targetUrl, title }) => (
      targetUrl === `/my/plugins?submission=${submitted.id}&section=overview`
      && title === '插件申请已开始审核'
    ));
    expect(relevantNotifications).toHaveLength(2);
    expect(new Set(relevantNotifications.map(({ id }) => id)).size).toBe(2);

    await page.reload();
    await expect(page.getByRole('dialog', { name: pluginName })).toBeVisible();
    await page.getByRole('dialog', { name: pluginName })
      .locator('aside nav')
      .getByRole('button', { name: /^历次稿件/ })
      .click();
    await expect(page.getByRole('dialog', { name: pluginName }).getByRole('heading', {
      name: '第 2 稿 · 正在审核',
      exact: true,
    })).toBeVisible();

    const persisted = readPersistedAudit(submitted.id, pluginSlug, repositoryUrl);
    expect(persisted.integrity).toBe('ok');
    expect(persisted.foreignKeyViolations).toEqual([]);
    expect(persisted.submission).toEqual([
      expect.objectContaining({
        id: submitted.id,
        decision: null,
        plugin_id: null,
        current_snapshot_id: revision2Id,
        current_review_case_id: secondCaseId,
      }),
    ]);
    expect(persisted.submission[0].status.toLowerCase()).toBe('in_review');
    expect(persisted.snapshots).toEqual([
      expect.objectContaining({
        id: revision1Id,
        revision_number: 1,
        resolved_commit: repositoryCommit,
      }),
      expect.objectContaining({
        id: revision2Id,
        revision_number: 2,
        resolved_commit: repositoryCommit,
        description: revisionDescription,
      }),
    ]);
    expect(persisted.reviewCases.map((reviewCase) => ({
      id: reviewCase.id,
      snapshot_id: reviewCase.snapshot_id,
      status: reviewCase.status.toLowerCase(),
      decision: reviewCase.decision?.toLowerCase() ?? null,
    }))).toEqual([
      { id: firstCaseId, snapshot_id: revision1Id, status: 'closed', decision: 'superseded' },
      { id: secondCaseId, snapshot_id: revision2Id, status: 'open', decision: null },
    ]);
    expect(persisted.events.map(({ id, event_type: eventType, case_id: caseId }) => ({
      id,
      event_type: eventType.toLowerCase(),
      case_id: caseId,
    }))).toEqual(finalApiEvents);
    expect(persisted.reviewJobs).toEqual([]);
    expect(persisted.plugins).toEqual([]);
    expect(persisted.notifications).toEqual([
      {
        id: expect.any(Number),
        title: '插件申请已开始审核',
        target_url: `/my/plugins?submission=${submitted.id}&section=overview`,
        dedupe_key: `review:${submitted.id}:case:${firstCaseId}:started`,
      },
      {
        id: expect.any(Number),
        title: '插件申请已开始审核',
        target_url: `/my/plugins?submission=${submitted.id}&section=overview`,
        dedupe_key: `review:${submitted.id}:case:${secondCaseId}:started`,
      },
    ]);
    expect(relevantNotifications
      .map(({ id, title, target_url: targetUrl }) => ({
        id,
        title,
        target_url: targetUrl,
      }))
      .sort((left, right) => left.id - right.id)).toEqual(
      persisted.notifications.map(({ id, title, target_url: targetUrl }) => ({
        id,
        title,
        target_url: targetUrl,
      })),
    );
    expect(pendingRevisionRequests).toBe(0);
    expect(revisionLedgerSnapshot()).toBe(quietRevisionLedgerSnapshot);

    const cleanupResponse = await page.context().request.post(
      `${API_BASE_URL}/review/submissions/${submitted.id}/withdraw`,
      {
        headers: { authorization: `Bearer ${await marketToken(page)}` },
        data: { note: 'E2E fixture cleanup after Revision response recovery verification.' },
      },
    );
    const cleanupBody = await cleanupResponse.text();
    expect(cleanupResponse.status(), cleanupBody).toBe(200);
    expect(JSON.parse(cleanupBody) as Submission).toMatchObject({
      id: submitted.id,
      status: 'closed',
      decision: 'canceled',
    });
    cleanupVerified = true;
  } finally {
    if (revisionRouteInstalled && revisionRoute !== null) {
      const routeToRemove = revisionRoute;
      await runBestEffortWithin(() => page.unroute(routeToRemove));
      revisionRouteInstalled = false;
    }
    if (revisionListenersAttached) {
      page.off('request', onRevisionRequest);
      page.off('response', onRevisionResponse);
      page.off('requestfinished', onRevisionRequestFinished);
      page.off('requestfailed', onRevisionRequestFailed);
      revisionListenersAttached = false;
    }
    if (reviewerContext !== null) {
      const contextToClose = reviewerContext;
      await runBestEffortWithin(() => contextToClose.close());
    }
    if (draft !== null && !cleanupVerified && authorToken !== null) {
      const draftId = draft.id;
      const cleanupToken = authorToken;
      await runBestEffortWithin(
        () => page.context().request.post(
          `${API_BASE_URL}/review/submissions/${draftId}/withdraw`,
          {
            headers: { authorization: `Bearer ${cleanupToken}` },
            data: { note: 'Best-effort E2E fixture cleanup after an interrupted assertion.' },
          },
        ),
        3_000,
      );
    }
  }
});
