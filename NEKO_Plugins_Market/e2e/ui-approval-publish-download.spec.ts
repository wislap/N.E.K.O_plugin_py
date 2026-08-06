import { createHash } from 'node:crypto';

import { expect, type Page, type Request, test } from '@playwright/test';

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
  current_snapshot: {
    plugin_name: string;
    plugin_slug: string;
    repo_url: string;
    resolved_commit: string | null;
  } | null;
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

type PublicPlugin = {
  id: number;
  name: string;
  slug: string;
  download_count: number;
  latest_version: {
    version: string;
    channel: string;
    package_url: string;
    package_sha256: string;
  } | null;
};

type E2EResponse = {
  status(): number;
  text(): Promise<string>;
};

const accounts = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/xxynet/n.e.k.o_plugin_store_search';
const releaseUrl = `${repositoryUrl}/releases/tag/v0.1.1`;
// This immutable plugin commit predates the repository's verification workflow,
// so the real review worker follows the supported manual-review degradation path.
const reviewCommit = '6e730e2cec11c3be6533740c4eae6f6aa0471c66';

async function submitWithBoundedGitHubRetry(
  page: Page,
  submissionId: number,
  initialResponse: E2EResponse,
) {
  let response = initialResponse;
  for (let attempt = 1; attempt <= 2 && response.status() !== 200; attempt += 1) {
    const body = await response.text();
    if (response.status() !== 400 || !body.includes('GitHub commit 解析暂时失败')) break;
    test.info().annotations.push({
      type: 'github-network-retry',
      description: `submit attempt ${attempt} hit a transient GitHub resolution failure`,
    });
    await new Promise((resolve) => setTimeout(resolve, attempt * 500));
    response = await page.context().request.post(
      `${API_BASE_URL}/review/submissions/${submissionId}/submit`,
      {
        headers: { authorization: `Bearer ${await marketToken(page)}` },
        data: { note: 'Retry after a transient GitHub resolution failure.' },
      },
    );
  }
  return response;
}

test('browser UI full flow deduplicates rapid upload and download actions', async ({ browser, page, request }) => {
  test.setTimeout(240_000);
  const pluginName = `Store Search UI E2E ${Date.now().toString(36)}`;
  let submitted: Submission;

  await test.step('author uploads and submits a real GitHub repository in the UI', async () => {
    await loginThroughOry(page, accounts.alice, '/upload');
    await page.getByLabel('仓库 URL').fill(repositoryUrl);
    await page.getByLabel('插件名称').fill(pluginName);
    await page.getByLabel('简介').fill('Real-browser approval, publishing, and download E2E fixture.');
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

    const draftRoutePattern = '**/api/v1/review/submissions/drafts';
    let draftRequestCount = 0;
    let submitRequestCount = 0;
    const countSubmitRequest = (browserRequest: Request) => {
      if (
        browserRequest.method() === 'POST'
        && /\/api\/v1\/review\/submissions\/\d+\/submit$/.test(new URL(browserRequest.url()).pathname)
      ) {
        submitRequestCount += 1;
      }
    };
    await page.route(draftRoutePattern, async (route) => {
      draftRequestCount += 1;
      const upstream = await route.fetch();
      await new Promise((resolve) => setTimeout(resolve, 350));
      await route.fulfill({ response: upstream });
    });
    page.on('request', countSubmitRequest);

    try {
      const draftResponsePromise = page.waitForResponse((response) => (
        response.request().method() === 'POST'
        && new URL(response.url()).pathname === '/api/v1/review/submissions/drafts'
      ));
      const submitResponsePromise = page.waitForResponse((response) => (
        response.request().method() === 'POST'
        && /\/api\/v1\/review\/submissions\/\d+\/submit$/.test(new URL(response.url()).pathname)
      ));
      await page.getByRole('button', { name: '提交审核申请' }).dblclick();
      await expect(page.getByRole('button', { name: '提交中...' })).toBeDisabled();

      const draftResponse = await draftResponsePromise;
      expect(draftResponse.status(), await draftResponse.text()).toBe(201);
      const draft = await draftResponse.json() as Submission;
      expect(draft.current_snapshot).toMatchObject({
        plugin_name: pluginName,
        plugin_slug: 'store_search',
        repo_url: repositoryUrl,
      });

      const submitResponse = await submitWithBoundedGitHubRetry(
        page,
        draft.id,
        await submitResponsePromise,
      );
      const submitBody = await submitResponse.text();
      expect(submitResponse.status(), submitBody).toBe(200);
      submitted = JSON.parse(submitBody) as Submission;
      expect(submitted).toMatchObject({
        id: draft.id,
        status: 'submitted',
        decision: null,
        current_snapshot_id: draft.current_snapshot_id,
      });

      expect(draftRequestCount, 'Rapid double-click should create one draft').toBe(1);
      expect(submitRequestCount, 'Rapid double-click should submit one draft').toBe(1);
      const mine = await apiJson<{ items: Submission[] }>(
        page,
        'GET',
        `/review/submissions/mine?q=${encodeURIComponent(pluginName)}&page_size=100`,
      );
      expect(
        mine.items.filter((item) => item.current_snapshot?.plugin_name === pluginName),
        'The real submission API should expose one persisted application',
      ).toHaveLength(1);
    } finally {
      page.off('request', countSubmitRequest);
      await page.unroute(draftRoutePattern);
    }

    if (!page.url().includes(`/my/plugins?submission=${submitted.id}`)) {
      await page.goto(`/#/my/plugins?submission=${submitted.id}`);
    }
    const submissionDialog = page.getByRole('dialog', { name: pluginName });
    await expect(submissionDialog).toBeVisible();

    await submissionDialog.locator('aside nav').getByRole('button', { name: /^版本更新/ }).click();
    await submissionDialog.getByRole('button', { name: '提交新 Revision' }).click();
    await submissionDialog.getByLabel('修复说明').fill(
      'Lock the review to the immutable release commit used by this real-GitHub fixture.',
    );
    await submissionDialog.getByLabel('分支或标签').fill(reviewCommit);
    await submissionDialog.getByLabel('commit（代码更新时填写新 SHA）').fill(reviewCommit);
    const revisionResponsePromise = page.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === `/api/v1/review/submissions/${submitted.id}/revision`
    ));
    await submissionDialog.getByRole('button', { name: '确认提交新 Revision' }).click();
    const revisionResponse = await revisionResponsePromise;
    const revisionBody = await revisionResponse.text();
    expect(revisionResponse.status(), revisionBody).toBe(200);
    submitted = JSON.parse(revisionBody) as Submission;
    expect(submitted.current_snapshot).toMatchObject({
      plugin_slug: 'store_search',
      resolved_commit: reviewCommit,
    });
    await expect(submissionDialog.getByText('Revision 2', { exact: false }).first()).toBeVisible();
  });

  expect(submitted.current_snapshot_id).toBeTruthy();

  await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
  const reviewerContext = await browser.newContext();
  const reviewerPage = await reviewerContext.newPage();
  let approved: Submission;
  try {
    await test.step('reviewer starts and approves the submission in the admin UI', async () => {
      await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
      await reviewerPage.goto(`/#/admin/review/workspace?submission=${submitted.id}`);
      await expect(reviewerPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
      await reviewerPage.getByPlaceholder('搜索插件、仓库...').fill(pluginName);
      const queueItem = reviewerPage.locator('aside').locator('button').filter({ hasText: pluginName });
      await expect(queueItem).toHaveCount(1);
      await queueItem.click();
      await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();

      const startResponsePromise = reviewerPage.waitForResponse((response) => (
        response.request().method() === 'POST'
        && new URL(response.url()).pathname === `/api/v1/admin/review/submissions/${submitted.id}/start`
      ));
      await reviewerPage.getByRole('button', { name: '接手人工审核' }).click();
      const startResponse = await startResponsePromise;
      const startBody = await startResponse.text();
      expect(startResponse.status(), startBody).toBe(200);
      const started = JSON.parse(startBody) as Submission;
      expect(started).toMatchObject({ status: 'in_review', decision: null });
      expect(started.current_review_case_id).toBeTruthy();

      await apiJson(
        reviewerPage,
        'POST',
        `/admin/review/submissions/${submitted.id}/snapshots/${submitted.current_snapshot_id}/checks/plugin.verify/jobs`,
        undefined,
        202,
      );
      runOneReviewJob('playwright-ui-golden-path');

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
      expect(gate.checks.find(({ check_id: checkId }) => checkId === 'plugin.verify'))
        .toMatchObject({ execution_state: 'idle' });

      await reviewerPage.getByRole('button', { name: '同步' }).click();
      const approveButton = reviewerPage.getByRole('button', { name: '通过', exact: true });
      await expect(approveButton).toBeEnabled();
      await reviewerPage.getByPlaceholder('审核结论摘要...').fill(
        'Real-browser E2E approval after the required automated review check.',
      );
      const approveResponsePromise = reviewerPage.waitForResponse((response) => (
        response.request().method() === 'POST'
        && new URL(response.url()).pathname === `/api/v1/admin/review/cases/${started.current_review_case_id}/approve`
      ));
      await approveButton.click();
      const approveResponse = await approveResponsePromise;
      const approveBody = await approveResponse.text();
      expect(approveResponse.status(), approveBody).toBe(200);
      approved = JSON.parse(approveBody) as Submission;
      expect(approved).toMatchObject({
        id: submitted.id,
        status: 'closed',
        decision: 'approved',
      });
      expect(approved.plugin_id).toBeTruthy();
    });
  } finally {
    await reviewerContext.close();
  }

  let published: PublishedVersion;
  await test.step('author publishes the GitHub Release through the versions UI', async () => {
    await page.goto('/#/my/plugins');
    const staleSubmissionDialog = page.getByRole('dialog', { name: pluginName });
    if (await staleSubmissionDialog.isVisible()) {
      await page.keyboard.press('Escape');
      await expect(staleSubmissionDialog).toBeHidden();
    }
    const submissionCard = page.locator('article').filter({ hasText: pluginName });
    await expect(submissionCard).toHaveCount(1);
    const candidatesResponsePromise = page.waitForResponse((response) => (
      response.request().method() === 'GET'
      && new URL(response.url()).pathname === `/api/v1/plugins/${approved.plugin_id}/versions/release-candidates`
    ), { timeout: 20_000 });
    await submissionCard.getByRole('link', { name: '发布新版本' }).click();
    const publishDialog = page.getByRole('dialog', { name: '发布新版本' });
    await expect(publishDialog).toBeVisible();
    const candidatesResponse = await candidatesResponsePromise;
    expect(candidatesResponse.status(), await candidatesResponse.text()).toBe(200);

    await publishDialog.getByLabel('GitHub Release URL').fill(releaseUrl);
    await publishDialog.getByLabel('Changelog（可选，支持 Markdown）').fill(
      'Published through the real author UI in the full browser E2E.',
    );
    const publishResponsePromise = page.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === `/api/v1/plugins/${approved.plugin_id}/versions/publish-from-release`
    ), { timeout: 60_000 });
    await publishDialog.getByRole('button', { name: '发布', exact: true }).click();
    const publishResponse = await publishResponsePromise;
    const publishBody = await publishResponse.text();
    expect(publishResponse.status(), publishBody).toBe(201);
    published = JSON.parse(publishBody) as PublishedVersion;
    expect(published).toMatchObject({
      plugin_id: approved.plugin_id,
      version: '0.1.1',
      channel: 'stable',
      is_latest: true,
      verification_status: 'unverified',
    });
    expect(published.package_url).toMatch(/\/store_search\.neko-plugin$/);
    expect(published.package_sha256).toMatch(/^[0-9a-f]{64}$/);
    await expect(publishDialog).toBeHidden();
    await expect(page.getByText('v0.1.1', { exact: true }).first()).toBeVisible();
  });

  await test.step('anonymous visitor downloads the published package from the public UI', async () => {
    const publicResponse = await request.get(`${API_BASE_URL}/plugins/${approved.plugin_id}`);
    expect(publicResponse.status()).toBe(200);
    const publicBefore = await publicResponse.json() as PublicPlugin;
    expect(publicBefore).toMatchObject({
      id: approved.plugin_id,
      name: pluginName,
      slug: 'store_search',
      latest_version: {
        version: '0.1.1',
        channel: 'stable',
        package_url: published.package_url,
        package_sha256: published.package_sha256,
      },
    });

    const publicContext = await browser.newContext();
    const publicPage = await publicContext.newPage();
    try {
      await publicPage.goto(`/#/plugin/${approved.plugin_id}`);
      await expect(publicPage.getByRole('heading', { name: pluginName }).first()).toBeVisible();
      const installButton = publicPage.getByRole('button', { name: /^(安装插件|安装到 N\.E\.K\.O)$/ });
      await expect(installButton).toBeEnabled();

      const downloadRoutePattern = `**/api/v1/plugins/${approved.plugin_id}/download`;
      let downloadRecordRequestCount = 0;
      await publicPage.route(downloadRoutePattern, async (route) => {
        downloadRecordRequestCount += 1;
        const upstream = await route.fetch();
        await new Promise((resolve) => setTimeout(resolve, 350));
        await route.fulfill({ response: upstream });
      });
      let packageNavigationRequestCount = 0;
      let packagePopupCount = 0;
      const countPackageNavigation = (browserRequest: Request) => {
        if (
          browserRequest.isNavigationRequest()
          && browserRequest.url() === published.package_url
        ) {
          packageNavigationRequestCount += 1;
        }
      };
      publicContext.on('request', countPackageNavigation);
      publicPage.on('popup', () => {
        packagePopupCount += 1;
      });
      const recordResponsePromise = publicPage.waitForResponse((response) => (
        response.request().method() === 'POST'
        && new URL(response.url()).pathname === `/api/v1/plugins/${approved.plugin_id}/download`
      ));
      const packageNavigationRequestPromise = publicContext.waitForEvent('request', {
        predicate: (browserRequest) => (
          browserRequest.isNavigationRequest()
          && browserRequest.url() === published.package_url
        ),
        timeout: 20_000,
      });
      const packagePopupPromise = publicPage.waitForEvent('popup');
      await installButton.dblclick();
      await expect(publicPage.getByRole('button', { name: '正在记录...' })).toBeDisabled();
      const recordResponse = await recordResponsePromise;
      expect(recordResponse.status(), await recordResponse.text()).toBe(200);
      const packageNavigationRequest = await packageNavigationRequestPromise;
      expect(packageNavigationRequest.url()).toBe(published.package_url);
      const packagePopup = await packagePopupPromise;
      expect(
        packageNavigationRequest.frame().page(),
        'The dynamic package navigation must belong to the popup opened by the install click',
      ).toBe(packagePopup);

      // The response delay has completed. Keep observing for a bounded quiet
      // window so an immediately-late duplicate cannot satisfy an eager poll.
      await new Promise((resolve) => setTimeout(resolve, 500));
      expect(downloadRecordRequestCount, 'Rapid double-click should record one download request').toBe(1);
      expect(packageNavigationRequestCount, 'Rapid double-click should navigate to the package once').toBe(1);
      expect(packagePopupCount, 'Rapid double-click should open one package popup').toBe(1);

      await expect.poll(async () => {
        const response = await request.get(`${API_BASE_URL}/plugins/${approved.plugin_id}`);
        return (await response.json() as PublicPlugin).download_count;
      }).toBe(publicBefore.download_count + 1);

      const packageResponse = await request.get(published.package_url, { timeout: 60_000 });
      expect(packageResponse.status()).toBe(200);
      const packageBytes = await packageResponse.body();
      expect(packageBytes.length).toBeGreaterThan(0);
      expect(createHash('sha256').update(packageBytes).digest('hex')).toBe(published.package_sha256);
      publicContext.off('request', countPackageNavigation);
      await publicPage.unroute(downloadRoutePattern);
    } finally {
      await publicContext.close();
    }
  });
});
