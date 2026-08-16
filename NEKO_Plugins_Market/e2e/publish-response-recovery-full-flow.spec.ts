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
  runOneReviewJob,
} from './market-auth-helpers';

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
};

type ReviewApprovalGate = {
  status: 'waiting' | 'ready' | 'blocked' | 'attention';
  can_approve: boolean;
  blockers: Array<{ code: string; message: string }>;
};

type PublishedVersion = {
  id: number;
  plugin_id: number;
  version: string;
  channel: string;
  is_latest: boolean;
  yanked_at: string | null;
  changelog: string | null;
  package_url: string;
  package_sha256: string;
  payload_hash: string | null;
  release_tag: string;
  release_url: string;
  source_commit: string | null;
  source_repo_url: string;
  verification_status: string;
};

type PublicPlugin = {
  id: number;
  name: string;
  slug: string;
  latest_version: {
    version: string;
    channel: string;
    package_url: string;
    package_sha256: string;
    payload_hash: string | null;
    verification_status: string;
  } | null;
};

type PublishLedgerEntry = {
  method: string;
  pathname: string;
  body: unknown;
  responseStatuses: number[];
  terminal: 'pending' | 'finished' | 'failed';
  failureText: string | null;
};

type PublishRouteResult =
  | { ok: true; version: PublishedVersion }
  | { ok: false; status: number; body: string };

type VersionAuditRow = {
  id: number;
  plugin_id: number;
  version: string;
  channel: string;
  is_latest: number;
  yanked_at: string | null;
  changelog: string | null;
  package_url: string;
  package_sha256: string;
  payload_hash: string | null;
  release_tag: string;
  release_url: string;
  source_commit: string | null;
  source_repo_url: string;
  verification_status: string;
};

type PersistedAudit = {
  versions: VersionAuditRow[];
  plugin: Array<{ id: number; slug: string; repo_url: string; status: string }>;
  submission: Array<{
    id: number;
    status: string;
    decision: string | null;
    plugin_id: number | null;
  }>;
  latestCount: number;
  integrity: string;
  foreignKeyViolations: unknown[];
};

const accounts = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/StarrySerendipity/n.e.k.o_plugin_codex_adapter';
const releaseUrl = `${repositoryUrl}/releases/tag/v0.1.0`;
const repositoryCommit = '70c582b91f4eb03f9cee4c393d3393e97f7b79a6';
const expectedReleaseSourceCommit: null = null;
const expectedPackageSha256 = '4a374de2d6b9ce3e65698fb522e286e91bbd81890f18d6d90f064b267a95f839';
const pluginSlug = 'codex_adapter';
const marketRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.join(marketRoot, 'plugin_market.db');

async function postWithBoundedGithubRetry<T>(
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
      description: `${pathname} attempt ${attempt} hit a transient GitHub resolution failure`,
    });
    if (attempt < 3) await new Promise((resolve) => setTimeout(resolve, attempt * 500));
  }
  expect(lastStatus, `POST ${pathname}: ${lastBody}`).toBe(200);
  throw new Error('unreachable');
}

async function runBestEffortWithin(action: () => Promise<unknown>, timeoutMs = 3_000) {
  await Promise.race([
    action().then(() => undefined).catch(() => undefined),
    new Promise<void>((resolve) => setTimeout(resolve, timeoutMs)),
  ]);
}

function readPersistedAudit(pluginId: number, submissionId: number): PersistedAudit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const versions = database.prepare(`
      SELECT id, plugin_id, version, channel, is_latest, yanked_at, changelog,
             package_url, package_sha256, payload_hash, release_tag, release_url,
             source_commit, source_repo_url, verification_status
      FROM versions
      WHERE plugin_id = ?
      ORDER BY id
    `).all(pluginId) as VersionAuditRow[];
    const plugin = database.prepare(`
      SELECT id, slug, repo_url, status
      FROM plugins
      WHERE id = ?
    `).all(pluginId) as PersistedAudit['plugin'];
    const submission = database.prepare(`
      SELECT id, status, decision, plugin_id
      FROM plugin_submissions
      WHERE id = ?
    `).all(submissionId) as PersistedAudit['submission'];
    const latest = database.prepare(`
      SELECT COUNT(*) AS count
      FROM versions
      WHERE plugin_id = ? AND channel = 'stable' AND is_latest = 1 AND yanked_at IS NULL
    `).get(pluginId) as { count: number };
    const integrity = database.prepare('PRAGMA integrity_check').get() as {
      integrity_check: string;
    };
    return {
      versions,
      plugin,
      submission,
      latestCount: latest.count,
      integrity: integrity.integrity_check,
      foreignKeyViolations: database.prepare('PRAGMA foreign_key_check').all(),
    };
  } finally {
    database.close();
  }
}

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'ignoreErrors' });
});

test('lost publish response converges to one durable version after explicit refresh', async ({
  browser,
  page,
  request,
}) => {
  test.setTimeout(180_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Publish response recovery ${unique}`;
  const changelog = `Response-loss recovery fixture ${unique}.`;
  const expectedPayload = {
    release_url: releaseUrl,
    channel: 'stable',
    changelog,
  };
  let draft: Submission | null = null;
  let approved: Submission | null = null;
  let reviewerContext: BrowserContext | null = null;
  let authorToken: string | null = null;
  let committedVersion: PublishedVersion | null = null;
  let publishRoute: string | null = null;
  let routeInstalled = false;
  let listenersAttached = false;
  let interceptedCount = 0;
  let quietAfterLoss: string | null = null;
  const publishLedger: PublishLedgerEntry[] = [];
  const publishLedgerByRequest = new Map<Request, PublishLedgerEntry>();
  const pendingPublishRequests = new Set<Request>();
  const isPublishPost = (browserRequest: Request) => (
    publishRoute !== null
    && browserRequest.method() === 'POST'
    && new URL(browserRequest.url()).pathname === publishRoute
  );
  const onPublishRequest = (browserRequest: Request) => {
    if (!isPublishPost(browserRequest)) return;
    const entry: PublishLedgerEntry = {
      method: browserRequest.method(),
      pathname: new URL(browserRequest.url()).pathname,
      body: browserRequest.postDataJSON(),
      responseStatuses: [],
      terminal: 'pending',
      failureText: null,
    };
    publishLedger.push(entry);
    publishLedgerByRequest.set(browserRequest, entry);
    pendingPublishRequests.add(browserRequest);
  };
  const onPublishResponse = (browserResponse: Response) => {
    const entry = publishLedgerByRequest.get(browserResponse.request());
    if (entry) entry.responseStatuses.push(browserResponse.status());
  };
  const finishPublishRequest = (browserRequest: Request, terminal: 'finished' | 'failed') => {
    const entry = publishLedgerByRequest.get(browserRequest);
    if (!entry || entry.terminal !== 'pending') return;
    entry.terminal = terminal;
    entry.failureText = terminal === 'failed'
      ? browserRequest.failure()?.errorText ?? 'unknown request failure'
      : null;
    pendingPublishRequests.delete(browserRequest);
  };
  const onPublishFinished = (browserRequest: Request) => finishPublishRequest(browserRequest, 'finished');
  const onPublishFailed = (browserRequest: Request) => finishPublishRequest(browserRequest, 'failed');
  const ledgerSnapshot = () => JSON.stringify({
    pending: pendingPublishRequests.size,
    entries: publishLedger,
  });
  const assertPublishLifecycleStable = () => {
    expect(quietAfterLoss, 'The post-loss lifecycle baseline must exist').not.toBeNull();
    expect(pendingPublishRequests.size).toBe(0);
    expect(interceptedCount).toBe(1);
    expect(ledgerSnapshot()).toBe(quietAfterLoss);
  };

  await page.addInitScript(() => {
    localStorage.setItem('neko.market.locale', 'zh-CN');
  });

  try {
    await test.step('create and approve an author-owned plugin through real Ory, Market, and GitHub', async () => {
      await loginThroughOry(page, accounts.alice, '/upload');
      authorToken = await marketToken(page);
      draft = await apiJson<Submission>(
        page,
        'POST',
        '/review/submissions/drafts',
        {
          repo_url: repositoryUrl,
          plugin_name: pluginName,
          plugin_slug: pluginSlug,
          description: `Real release response-loss fixture ${unique}.`,
          short_description: 'Publish response-loss recovery E2E.',
          zone_slug: 'function',
          tags: ['E2E'],
          submitted_ref: repositoryCommit,
          resolved_commit: repositoryCommit,
          commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
          license_name: 'MIT',
          metadata: { source: 'publish_response_recovery_e2e' },
        },
        201,
      );
      const submitted = await postWithBoundedGithubRetry<Submission>(
        page,
        `/review/submissions/${draft.id}/submit`,
        { note: 'Submit the immutable release fixture for response-loss recovery.' },
      );
      expect(submitted).toMatchObject({ status: 'submitted', decision: null });
      expect(submitted.current_snapshot_id).toBeTruthy();

      await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
      reviewerContext = await browser.newContext();
      const reviewerPage = await reviewerContext.newPage();
      await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
      const started = await apiJson<Submission>(
        reviewerPage,
        'POST',
        `/admin/review/submissions/${submitted.id}/start`,
        { note: 'Start real response-loss fixture review.' },
      );
      expect(started.current_review_case_id).toBeTruthy();
      await apiJson(
        reviewerPage,
        'POST',
        `/admin/review/submissions/${submitted.id}/snapshots/${submitted.current_snapshot_id}/checks/plugin.verify/jobs`,
        undefined,
        202,
      );
      runOneReviewJob('playwright-publish-response-loss');
      const gate = await apiJson<ReviewApprovalGate>(
        reviewerPage,
        'GET',
        `/admin/review/submissions/${submitted.id}/approval-gate`,
      );
      expect(gate).toMatchObject({ status: 'ready', can_approve: true, blockers: [] });
      approved = await apiJson<Submission>(
        reviewerPage,
        'POST',
        `/admin/review/cases/${started.current_review_case_id}/approve`,
        {
          summary: 'Real review completed before publish response-loss verification.',
          force: false,
        },
      );
      expect(approved).toMatchObject({ status: 'closed', decision: 'approved' });
      expect(approved.plugin_id).toBeTruthy();
    });

    const pluginId = approved.plugin_id as number;
    publishRoute = `/api/v1/plugins/${pluginId}/versions/publish-from-release`;
    const publishRoutePattern = `**${publishRoute}`;

    await test.step('commit the real release, then lose only the browser response', async () => {
      await page.goto(`/#/plugin/${pluginId}?tab=versions&action=publish`);
      const publishDialog = page.getByRole('dialog', { name: '发布新版本' });
      await expect(publishDialog).toBeVisible();
      await publishDialog.getByLabel('GitHub Release URL').fill(releaseUrl);
      await publishDialog.getByLabel('Changelog（可选，支持 Markdown）').fill(changelog);

      page.on('request', onPublishRequest);
      page.on('response', onPublishResponse);
      page.on('requestfinished', onPublishFinished);
      page.on('requestfailed', onPublishFailed);
      listenersAttached = true;

      let resolvePublishResult!: (result: PublishRouteResult) => void;
      let rejectPublishResult!: (error: unknown) => void;
      const publishResultPromise = new Promise<PublishRouteResult>((resolve, reject) => {
        resolvePublishResult = resolve;
        rejectPublishResult = reject;
      });
      await page.route(publishRoutePattern, async (route) => {
        if (!isPublishPost(route.request())) {
          await route.continue();
          return;
        }
        interceptedCount += 1;
        try {
          const upstream = await route.fetch({ timeout: 60_000 });
          const body = await upstream.text();
          if (upstream.status() !== 201) {
            await route.fulfill({ response: upstream, body });
            resolvePublishResult({
              ok: false,
              status: upstream.status(),
              body,
            });
            return;
          }
          const created = JSON.parse(body) as PublishedVersion;
          await route.abort('connectionreset');
          resolvePublishResult({ ok: true, version: created });
        } catch (error) {
          rejectPublishResult(error);
          await route.abort('failed').catch(() => undefined);
        }
      });
      routeInstalled = true;

      const publishButton = publishDialog.getByRole('button', { name: '发布', exact: true });
      await publishButton.click();
      const publishResult = await publishResultPromise;
      if (!publishResult.ok) {
        throw new Error(`real publish returned ${publishResult.status}: ${publishResult.body}`);
      }
      committedVersion = publishResult.version;
      await expect.poll(() => publishLedger[0]?.terminal).toBe('failed');
      expect(committedVersion).toMatchObject({
        plugin_id: pluginId,
        version: '0.1.0',
        channel: 'stable',
        is_latest: true,
        yanked_at: null,
        changelog,
        release_url: releaseUrl,
        release_tag: '0.1.0',
        source_repo_url: repositoryUrl,
        source_commit: expectedReleaseSourceCommit,
        package_sha256: expectedPackageSha256,
      });
      expect(committedVersion.package_url).toMatch(/\/codex_adapter\.neko-plugin$/);
      await expect(page.locator('[data-sonner-toast]')).toHaveCount(1);
      await expect(page.getByText('发布版本失败', { exact: true })).toBeVisible();
      await expect(publishButton).toBeEnabled();
      await expect.poll(() => pendingPublishRequests.size).toBe(0);
      expect(publishLedger).toEqual([
        expect.objectContaining({
          method: 'POST',
          pathname: publishRoute,
          body: expectedPayload,
          responseStatuses: [],
          terminal: 'failed',
        }),
      ]);

      quietAfterLoss = ledgerSnapshot();
      await new Promise((resolve) => setTimeout(resolve, 750));
      expect(ledgerSnapshot(), 'The client must not automatically replay an ambiguous write').toBe(quietAfterLoss);
      expect(interceptedCount).toBe(1);

      await publishDialog.getByRole('button', { name: '取消', exact: true }).click();
      await expect(publishDialog).toBeHidden();
      const refreshResponsePromise = page.waitForResponse((response) => (
        response.request().method() === 'GET'
        && new URL(response.url()).pathname === `/api/v1/plugins/${pluginId}/versions/manage`
      ));
      await page.getByRole('button', { name: '刷新', exact: true }).click();
      const refreshResponse = await refreshResponsePromise;
      expect(refreshResponse.status(), await refreshResponse.text()).toBe(200);
      await expect(page.getByText('v0.1.0', { exact: true })).toHaveCount(1);
      expect(ledgerSnapshot()).toBe(quietAfterLoss);
    });

    await test.step('public API and durable SQLite state contain exactly one latest version', async () => {
      const pluginId = approved.plugin_id as number;
      const versionsResponse = await request.get(
        `${API_BASE_URL}/plugins/${pluginId}/versions?include_yanked=true`,
      );
      expect(versionsResponse.status()).toBe(200);
      const publicVersions = await versionsResponse.json() as PublishedVersion[];
      expect(publicVersions).toEqual([expect.objectContaining({
        id: committedVersion.id,
        plugin_id: pluginId,
        version: committedVersion.version,
        channel: committedVersion.channel,
        is_latest: true,
        package_url: committedVersion.package_url,
        package_sha256: expectedPackageSha256,
        payload_hash: committedVersion.payload_hash,
        release_url: committedVersion.release_url,
        release_tag: committedVersion.release_tag,
        source_commit: expectedReleaseSourceCommit,
        source_repo_url: committedVersion.source_repo_url,
      })]);

      const latestResponse = await request.get(`${API_BASE_URL}/plugins/${pluginId}/versions/latest`);
      expect(latestResponse.status()).toBe(200);
      expect(await latestResponse.json() as PublishedVersion).toMatchObject(publicVersions[0]);

      const pluginResponse = await request.get(`${API_BASE_URL}/plugins/${pluginId}`);
      expect(pluginResponse.status()).toBe(200);
      expect(await pluginResponse.json() as PublicPlugin).toMatchObject({
        id: pluginId,
        name: pluginName,
        slug: pluginSlug,
        latest_version: {
          version: committedVersion.version,
          channel: committedVersion.channel,
          package_url: committedVersion.package_url,
          package_sha256: expectedPackageSha256,
          payload_hash: committedVersion.payload_hash,
          verification_status: committedVersion.verification_status,
        },
      });

      const audit = readPersistedAudit(pluginId, draft.id);
      expect(audit.integrity).toBe('ok');
      expect(audit.foreignKeyViolations).toEqual([]);
      expect(audit.plugin).toEqual([
        expect.objectContaining({
          id: pluginId,
          slug: pluginSlug,
          repo_url: repositoryUrl,
        }),
      ]);
      expect(audit.plugin[0]?.status.toLowerCase()).toBe('approved');
      expect(audit.latestCount).toBe(1);
      expect(audit.versions).toEqual([
        expect.objectContaining({
          id: committedVersion.id,
          plugin_id: pluginId,
          version: committedVersion.version,
          channel: committedVersion.channel,
          is_latest: 1,
          yanked_at: null,
          changelog,
          package_url: committedVersion.package_url,
          package_sha256: expectedPackageSha256,
          payload_hash: committedVersion.payload_hash,
          release_tag: committedVersion.release_tag,
          release_url: committedVersion.release_url,
          source_commit: expectedReleaseSourceCommit,
          source_repo_url: committedVersion.source_repo_url,
          verification_status: committedVersion.verification_status,
        }),
      ]);
    });

    assertPublishLifecycleStable();
    await apiJson(
      page,
      'POST',
      `/plugins/${approved.plugin_id}/versions/${committedVersion.id}/yank`,
      { reason: 'E2E fixture cleanup after publish response-loss verification.' },
    );
    const deleteResponse = await page.context().request.delete(
      `${API_BASE_URL}/plugins/${approved.plugin_id}`,
      { headers: { authorization: `Bearer ${authorToken}` } },
    );
    const deleteBody = await deleteResponse.text();
    expect(deleteResponse.status(), deleteBody).toBe(200);
    expect(JSON.parse(deleteBody)).toEqual({ success: true, message: '插件已删除' });

    const deletedPluginResponse = await request.get(
      `${API_BASE_URL}/plugins/${approved.plugin_id}`,
    );
    expect(deletedPluginResponse.status()).toBe(404);
    const deletedLatestResponse = await request.get(
      `${API_BASE_URL}/plugins/${approved.plugin_id}/versions/latest`,
    );
    expect(deletedLatestResponse.status()).toBe(404);
    const deletedVersionsResponse = await request.get(
      `${API_BASE_URL}/plugins/${approved.plugin_id}/versions?include_yanked=true`,
    );
    expect(deletedVersionsResponse.status()).toBe(404);
    const cleanedSubmission = await apiJson<Submission>(
      page,
      'GET',
      `/review/submissions/${draft.id}`,
    );
    expect(cleanedSubmission.plugin_id).toBeNull();
    const cleanedAudit = readPersistedAudit(approved.plugin_id, draft.id);
    expect(cleanedAudit.plugin).toEqual([]);
    expect(cleanedAudit.versions).toEqual([]);
    expect(cleanedAudit.latestCount).toBe(0);
    expect(cleanedAudit.submission).toEqual([
      expect.objectContaining({
        id: draft.id,
        plugin_id: null,
      }),
    ]);
    expect(cleanedAudit.submission[0]?.status.toLowerCase()).toBe('closed');
    expect(cleanedAudit.submission[0]?.decision?.toLowerCase()).toBe('approved');
    expect(cleanedAudit.integrity).toBe('ok');
    expect(cleanedAudit.foreignKeyViolations).toEqual([]);
    assertPublishLifecycleStable();
  } finally {
    try {
      if (quietAfterLoss !== null) {
        assertPublishLifecycleStable();
      }
    } finally {
      if (routeInstalled && publishRoute !== null) {
        await runBestEffortWithin(() => page.unroute(`**${publishRoute}`));
      }
      if (listenersAttached) {
        page.off('request', onPublishRequest);
        page.off('response', onPublishResponse);
        page.off('requestfinished', onPublishFinished);
        page.off('requestfailed', onPublishFailed);
      }
      if (reviewerContext !== null) {
        await runBestEffortWithin(() => reviewerContext?.close());
      }
      if (approved?.plugin_id && authorToken) {
        const pluginId = approved.plugin_id;
        const cleanupToken = authorToken;
        await runBestEffortWithin(
          () => page.context().request.delete(
            `${API_BASE_URL}/plugins/${pluginId}`,
            {
              headers: { authorization: `Bearer ${cleanupToken}` },
            },
          ),
        );
      }
      if (!approved && draft && authorToken) {
        const draftId = draft.id;
        const cleanupToken = authorToken;
        await runBestEffortWithin(
          () => page.context().request.post(
            `${API_BASE_URL}/review/submissions/${draftId}/withdraw`,
            {
              headers: { authorization: `Bearer ${cleanupToken}` },
              data: { note: 'Best-effort cleanup of interrupted response-loss fixture.' },
            },
          ),
        );
      }
    }
  }
});
