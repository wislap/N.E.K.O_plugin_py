import { createHash } from 'node:crypto';

import { expect, type Page, test } from '@playwright/test';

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

const loginCredentials = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/StarrySerendipity/n.e.k.o_plugin_codex_adapter';
const releaseUrl = `${repositoryUrl}/releases/tag/v0.1.0`;
const submissionCommit = '70c582b91f4eb03f9cee4c393d3393e97f7b79a6';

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

  await ensurePluginAdminReviewer(browser, loginCredentials.root, loginCredentials.reviewer);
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
