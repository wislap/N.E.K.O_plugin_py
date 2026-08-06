import { createHash } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  expect,
  type APIRequestContext,
  type BrowserContext,
  type Page,
  test,
} from '@playwright/test';

import {
  apiJson,
  ensurePluginAdminReviewer,
  type LoginCredentials,
  loginThroughOry,
  marketToken,
  runOneReviewJob,
} from './market-auth-helpers';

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

type CleanupAudit = {
  pluginIds: number[];
  versionPluginIds: number[];
  submissionPluginId: number | null;
  integrity: string;
  foreignKeyViolations: unknown[];
};

const loginCredentials = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/StarrySerendipity/n.e.k.o_plugin_codex_adapter';
const releaseUrl = `${repositoryUrl}/releases/tag/v0.1.0`;
const submissionCommit = '70c582b91f4eb03f9cee4c393d3393e97f7b79a6';
const pluginSlug = 'codex_adapter';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH ?? path.join(marketRoot, 'plugin_market.db');
const CLEANUP_REQUEST_TIMEOUT_MS = 5_000;

function normalizeError(error: unknown, label: string): Error {
  if (error instanceof Error) return error;
  return new Error(`${label}: ${String(error)}`, { cause: error });
}

function retainNullable<T>(value: T | null): T | null {
  return value;
}

async function collectFailure(
  failures: Error[],
  label: string,
  action: () => Promise<unknown>,
) {
  try {
    await action();
  } catch (error) {
    failures.push(new Error(
      `${label}: ${error instanceof Error ? error.message : String(error)}`,
      { cause: error },
    ));
  }
}

function readPluginIdsForSlug(slug: string): number[] {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    return (database
      .prepare('SELECT id FROM plugins WHERE slug = ? ORDER BY id')
      .all(slug) as Array<{ id: number }>).map(({ id }) => id);
  } finally {
    database.close();
  }
}

function readCleanupAudit(
  slug: string,
  submissionId: number | null,
  candidatePluginIds: number[],
): CleanupAudit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const pluginIds = (database
      .prepare('SELECT id FROM plugins WHERE slug = ? ORDER BY id')
      .all(slug) as Array<{ id: number }>).map(({ id }) => id);
    const versionPluginIds = candidatePluginIds.length > 0
      ? (
        database.prepare(
          `SELECT plugin_id FROM versions
           WHERE plugin_id IN (${candidatePluginIds.map(() => '?').join(',')})
           ORDER BY id`,
        ).all(...candidatePluginIds) as Array<{ plugin_id: number }>
      ).map(({ plugin_id: pluginId }) => pluginId)
      : [];
    const submission = submissionId === null
      ? undefined
      : database.prepare(
        'SELECT plugin_id FROM plugin_submissions WHERE id = ?',
      ).get(submissionId) as { plugin_id: number | null } | undefined;
    const integrity = database.prepare('PRAGMA integrity_check').get() as {
      integrity_check: string;
    };
    return {
      pluginIds,
      versionPluginIds,
      submissionPluginId: submission?.plugin_id ?? null,
      integrity: integrity.integrity_check,
      foreignKeyViolations: database.prepare('PRAGMA foreign_key_check').all(),
    };
  } finally {
    database.close();
  }
}

async function cleanupGoldenFixture(args: {
  request: APIRequestContext;
  authorToken: string | null;
  submissionId: number | null;
  knownPluginIds: number[];
}) {
  const { request, authorToken, submissionId, knownPluginIds } = args;
  const failures: Error[] = [];
  const candidatePluginIds = new Set(knownPluginIds);

  await collectFailure(failures, 'discover codex_adapter cleanup targets', async () => {
    for (const pluginId of readPluginIdsForSlug(pluginSlug)) {
      candidatePluginIds.add(pluginId);
    }
  });

  if (candidatePluginIds.size > 0 && authorToken === null) {
    failures.push(new Error('delete plugin fixtures: author token is unavailable'));
  } else if (authorToken !== null) {
    for (const pluginId of candidatePluginIds) {
      await collectFailure(failures, `delete plugin ${pluginId}`, async () => {
        const response = await request.delete(`${API_BASE_URL}/plugins/${pluginId}`, {
          headers: { authorization: `Bearer ${authorToken}` },
          timeout: CLEANUP_REQUEST_TIMEOUT_MS,
        });
        const body = await response.text();
        if (![200, 404].includes(response.status())) {
          throw new Error(`expected 200 or 404, got ${response.status()}: ${body}`);
        }
      });
    }
  }

  if (submissionId !== null && authorToken === null) {
    failures.push(new Error('submission cleanup: author token is unavailable'));
  } else if (submissionId !== null && authorToken !== null) {
    await collectFailure(failures, `withdraw submission ${submissionId}`, async () => {
      const response = await request.post(
        `${API_BASE_URL}/review/submissions/${submissionId}/withdraw`,
        {
          headers: { authorization: `Bearer ${authorToken}` },
          data: { note: 'Cleanup of approval/publish golden-path fixture.' },
          timeout: CLEANUP_REQUEST_TIMEOUT_MS,
        },
      );
      const body = await response.text();
      const alreadyClosed = response.status() === 400
        && (JSON.parse(body) as { detail?: string }).detail === '已关闭的申请不能撤回';
      if (response.status() !== 200 && !alreadyClosed) {
        throw new Error(
          `expected 200 or exact already-closed 400, got ${response.status()}: ${body}`,
        );
      }
    });
    await collectFailure(failures, `verify submission ${submissionId} cleanup`, async () => {
      const response = await request.get(
        `${API_BASE_URL}/review/submissions/${submissionId}`,
        {
          headers: { authorization: `Bearer ${authorToken}` },
          timeout: CLEANUP_REQUEST_TIMEOUT_MS,
        },
      );
      const body = await response.text();
      if (response.status() !== 200) {
        throw new Error(`expected 200, got ${response.status()}: ${body}`);
      }
      const submission = JSON.parse(body) as Submission;
      if (submission.plugin_id !== null) {
        throw new Error(`plugin_id is still ${submission.plugin_id}`);
      }
    });
  }

  for (const pluginId of candidatePluginIds) {
    await collectFailure(failures, `verify plugin ${pluginId} is absent`, async () => {
      const response = await request.get(`${API_BASE_URL}/plugins/${pluginId}`, {
        timeout: CLEANUP_REQUEST_TIMEOUT_MS,
      });
      const body = await response.text();
      if (response.status() !== 404) {
        throw new Error(`expected 404, got ${response.status()}: ${body}`);
      }
    });
  }

  await collectFailure(failures, 'verify final SQLite cleanup', async () => {
    const audit = readCleanupAudit(
      pluginSlug,
      submissionId,
      [...candidatePluginIds],
    );
    expect(audit.pluginIds).toEqual([]);
    expect(audit.versionPluginIds).toEqual([]);
    expect(audit.submissionPluginId).toBeNull();
    expect(audit.integrity).toBe('ok');
    expect(audit.foreignKeyViolations).toEqual([]);
  });

  if (failures.length > 0) {
    throw new AggregateError(
      failures,
      `approval/publish fixture cleanup failed in ${failures.length} place(s)`,
    );
  }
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
      timeout: 30_000,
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

test('author submission can be legally approved, published, and downloaded publicly', async ({
  browser,
  page,
  request,
}) => {
  test.setTimeout(180_000);
  const pluginName = `Codex Adapter E2E ${Date.now().toString(36)}`;
  let authorToken: string | null = null;
  let draft: Submission | null = null;
  let approvedPluginId: number | null = null;
  let reviewerContext: BrowserContext | null = null;
  let publicContext: BrowserContext | null = null;
  let primaryError: Error | null = null;
  const cleanupFailures: Error[] = [];

  try {
    await loginThroughOry(page, loginCredentials.alice, '/upload');
    authorToken = await marketToken(page);
    const preview = await postWithBoundedGitHubRetry<RepositoryPreview>(
      page,
      '/review/submissions/repository-preview',
      { repo_url: repositoryUrl, submitted_ref: submissionCommit },
    );
    expect(preview).toMatchObject({
      plugin_id: pluginSlug,
      resolved_commit: submissionCommit,
    });

    draft = await apiJson<Submission>(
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

    await ensurePluginAdminReviewer(
      browser,
      loginCredentials.root,
      loginCredentials.reviewer,
    );
    reviewerContext = await browser.newContext();
    const reviewerPage = await reviewerContext.newPage();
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

    runOneReviewJob('playwright-golden-path');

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
    const verificationCheck = gate.checks.find(
      ({ check_id: checkId }) => checkId === 'plugin.verify',
    );
    expect(verificationCheck).toMatchObject({
      check_id: 'plugin.verify',
      execution_state: 'idle',
    });
    expect(['workflow_missing', 'workflow_disabled', 'workflow_not_run']).toContain(
      verificationCheck?.diagnostic_code,
    );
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
    if (approved.plugin_id === null) throw new Error('approved plugin id is unavailable');
    approvedPluginId = approved.plugin_id;
    const pluginId = approvedPluginId;

    const publicBeforeRelease = await request.get(`${API_BASE_URL}/plugins/${pluginId}`, {
      timeout: 30_000,
    });
    expect(publicBeforeRelease.status()).toBe(200);
    expect((await publicBeforeRelease.json() as PublicPlugin).latest_version).toBeNull();

    const published = await apiJson<PublishedVersion>(
      page,
      'POST',
      `/plugins/${pluginId}/versions/publish-from-release`,
      {
        release_url: releaseUrl,
        channel: 'stable',
        changelog: 'E2E golden-path release',
      },
      201,
    );
    expect(published).toMatchObject({
      plugin_id: pluginId,
      version: '0.1.0',
      channel: 'stable',
      is_latest: true,
      verification_status: 'unverified',
    });
    expect(published.package_url).toMatch(/\/codex_adapter\.neko-plugin$/);
    expect(published.package_sha256).toMatch(/^[0-9a-f]{64}$/);

    const publicDetail = await request.get(`${API_BASE_URL}/plugins/${pluginId}`, {
      timeout: 30_000,
    });
    expect(publicDetail.status()).toBe(200);
    const publicPlugin = await publicDetail.json() as PublicPlugin;
    expect(publicPlugin).toMatchObject({
      id: pluginId,
      name: pluginName,
      slug: pluginSlug,
      latest_version: {
        version: '0.1.0',
        channel: 'stable',
        package_url: published.package_url,
        package_sha256: published.package_sha256,
      },
    });

    const packageResponse = await request.get(published.package_url, {
      timeout: 60_000,
    });
    expect(packageResponse.status()).toBe(200);
    const packageBytes = await packageResponse.body();
    expect(packageBytes.length).toBeGreaterThan(0);
    expect(createHash('sha256').update(packageBytes).digest('hex')).toBe(
      published.package_sha256,
    );

    publicContext = await browser.newContext();
    const publicPage = await publicContext.newPage();
    await publicPage.goto(`/#/plugin/${pluginId}`);
    await expect(
      publicPage.getByRole('heading', { name: pluginName }).first(),
    ).toBeVisible();
    const installButton = publicPage.getByRole('button', {
      name: /^(安装插件|安装到 N\.E\.K\.O)$/,
    });
    await expect(installButton).toBeEnabled();

    const beforeDownloads = publicPlugin.download_count;
    const recordResponsePromise = publicPage.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === `/api/v1/plugins/${pluginId}/download`
    ));
    await installButton.click();
    expect((await recordResponsePromise).status()).toBe(200);

    await expect.poll(async () => {
      const response = await request.get(`${API_BASE_URL}/plugins/${pluginId}`, {
        timeout: 30_000,
      });
      return (await response.json() as PublicPlugin).download_count;
    }).toBe(beforeDownloads + 1);

    await cleanupGoldenFixture({
      request,
      authorToken,
      submissionId: draft.id,
      knownPluginIds: [pluginId],
    });
  } catch (error) {
    primaryError = normalizeError(error, 'approval/publish golden path failed');
  } finally {
    const cleanupPublicContext = retainNullable<BrowserContext>(publicContext);
    if (cleanupPublicContext !== null) {
      await collectFailure(
        cleanupFailures,
        'close public browser context',
        () => cleanupPublicContext.close({ reason: 'golden E2E cleanup' }),
      );
    }
    const cleanupReviewerContext = retainNullable<BrowserContext>(reviewerContext);
    if (cleanupReviewerContext !== null) {
      await collectFailure(
        cleanupFailures,
        'close reviewer browser context',
        () => cleanupReviewerContext.close({ reason: 'golden E2E cleanup' }),
      );
    }
    const cleanupDraft = retainNullable<Submission>(draft);
    const cleanupToken = retainNullable<string>(authorToken);
    const cleanupPluginId = retainNullable<number>(approvedPluginId);
    await collectFailure(cleanupFailures, 'cleanup golden fixture in finally', () => (
      cleanupGoldenFixture({
        request,
        authorToken: cleanupToken,
        submissionId: cleanupDraft?.id ?? null,
        knownPluginIds: cleanupPluginId === null ? [] : [cleanupPluginId],
      })
    ));
  }

  if (primaryError !== null && cleanupFailures.length > 0) {
    throw new AggregateError(
      [primaryError, ...cleanupFailures],
      `approval/publish main flow and cleanup failed in ${cleanupFailures.length} cleanup place(s)`,
      { cause: primaryError },
    );
  }
  if (primaryError !== null) throw primaryError;
  if (cleanupFailures.length > 0) {
    throw new AggregateError(
      cleanupFailures,
      `approval/publish cleanup failed in ${cleanupFailures.length} place(s)`,
    );
  }
});
