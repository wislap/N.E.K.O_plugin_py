import { expect, type Browser, type Page, test } from '@playwright/test';

type EmailLoginCredentials = {
  email: string;
  password: string;
};

type RepositoryPreview = {
  resolved_commit: string;
  submitted_ref: string;
  commit_url: string;
  plugin_id: string | null;
  description: string | null;
  short_description: string | null;
  license_name: string | null;
};

type SubmissionSnapshot = {
  id: number;
  revision_number: number;
  plugin_name: string;
  resolved_commit: string | null;
};

type ReviewComment = {
  id: number;
  case_id: number;
  body: string;
};

type ReviewCase = {
  id: number;
  snapshot_id: number;
  status: 'open' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
  decision_summary: string | null;
  comments: ReviewComment[];
};

type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  decision: 'approved' | 'rejected' | 'canceled' | 'superseded' | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
  current_snapshot: SubmissionSnapshot | null;
  snapshots?: SubmissionSnapshot[];
  review_cases?: ReviewCase[];
};

type SubmissionWorkspace = {
  submission: Submission;
  overview: { current_revision: number };
  feedback: Array<{
    id: number;
    case_id: number;
    revision_number: number;
    body: string;
    disposition: 'current_action' | 'awaiting_recheck' | 'resolved' | 'historical';
    actionable: boolean;
  }>;
};

const loginCredentials = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, EmailLoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const AUTH_WEB_URL = process.env.E2E_AUTH_WEB_URL ?? 'http://127.0.0.1:4455';
const repositoryUrl = 'https://github.com/wislap/n.e.k.o_plugin_lifekit';
const initialCommit = 'a192683e68f10255f550b01d9d40cd35e3146ef0';
const revisedCommit = 'db64fb5e1cef020cc7f453b7b624f3803eb24e9b';

async function submitOryLogin(page: Page, credentials: EmailLoginCredentials) {
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page
    .locator('input[name="identifier"], input[name="traits.email"], input[type="email"]')
    .first()
    .fill(credentials.email);
  await page.locator('input[name="password"], input[type="password"]').first().fill(credentials.password);
  await page.locator('form').first().locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname !== '/auth');
  if (new URL(page.url()).pathname === '/oauth2/consent') {
    await page.getByRole('button', { name: '确认授权' }).click();
  }
}

async function loginThroughOry(page: Page, credentials: EmailLoginCredentials, next: string) {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await submitOryLogin(page, credentials);
  await expect(page).toHaveURL(new RegExp(`#${next.replace(/\//g, '\\/')}`));
  await expect.poll(() => page.evaluate(() => localStorage.getItem('token'))).toBeTruthy();
}

async function marketToken(page: Page) {
  const token = await page.evaluate(() => localStorage.getItem('token'));
  expect(token, 'Market access token should exist after Ory login').toBeTruthy();
  return token as string;
}

async function apiJson<T>(
  page: Page,
  method: 'GET' | 'POST',
  pathname: string,
  data?: Record<string, unknown>,
  expectedStatus = 200,
) {
  const response = await page.context().request.fetch(`${API_BASE_URL}${pathname}`, {
    method,
    headers: { authorization: `Bearer ${await marketToken(page)}` },
    data,
  });
  const body = await response.text();
  expect(response.status(), `${method} ${pathname}: ${body}`).toBe(expectedStatus);
  return JSON.parse(body) as T;
}

async function ensureReviewerRole(browser: Browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  try {
    await loginThroughOry(page, loginCredentials.root, '/my/plugins');
    await page.goto(`${AUTH_WEB_URL}/admin/access?app=market&q=${encodeURIComponent(loginCredentials.reviewer.email)}`);
    await expect(page.getByRole('heading', { name: '成员授权' })).toBeVisible();

    const reviewer = page.locator('.admin-access-member-candidates button').filter({
      hasText: loginCredentials.reviewer.email,
    });
    await expect(reviewer).toHaveCount(1);
    await reviewer.click();
    await expect(page.locator('.admin-access-member-result')).toBeVisible();

    const assignedPluginAdmin = page
      .locator('.admin-access-member-result .admin-chip')
      .filter({ hasText: 'plugin_admin' });
    if (await assignedPluginAdmin.count() === 0) {
      await page.getByLabel('选择角色').selectOption('plugin_admin');
      await page.getByRole('button', { name: '授予角色' }).click();
      await expect(assignedPluginAdmin).toHaveCount(1);
    }
  } finally {
    await context.close();
  }
}

test('rejected submission can be revised without carrying the old review into the new revision', async ({ browser, page }) => {
  test.setTimeout(120_000);
  const unique = Date.now().toString(36);
  const pluginName = `Lifekit reject revision ${unique}`;
  const rejectionSummary = `E2E rejection ${unique}: update the workflow commit`;
  const feedbackBody = `E2E feedback ${unique}: workflow evidence must come from the maintained commit.`;
  const revisionNote = `E2E revision ${unique}: moved to the maintained workflow commit.`;

  await loginThroughOry(page, loginCredentials.alice, '/upload');
  const preview = await apiJson<RepositoryPreview>(
    page,
    'POST',
    '/review/submissions/repository-preview',
    { repo_url: repositoryUrl, submitted_ref: initialCommit },
  );
  expect(preview).toMatchObject({
    plugin_id: 'lifekit',
    submitted_ref: initialCommit,
    resolved_commit: initialCommit,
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
      metadata: { source: 'reject_revision_e2e' },
    },
    201,
  );
  const submitted = await apiJson<Submission>(
    page,
    'POST',
    `/review/submissions/${draft.id}/submit`,
    { note: `E2E initial submission ${unique}` },
  );
  expect(submitted).toMatchObject({ status: 'submitted', decision: null });
  expect(submitted.current_snapshot?.revision_number).toBe(1);

  await ensureReviewerRole(browser);
  const reviewerContext = await browser.newContext();
  const reviewerPage = await reviewerContext.newPage();
  await loginThroughOry(reviewerPage, loginCredentials.reviewer, '/admin');

  const firstReview = await apiJson<Submission>(
    reviewerPage,
    'POST',
    `/admin/review/submissions/${submitted.id}/start`,
    { note: `E2E first review ${unique}` },
  );
  const firstCaseId = firstReview.current_review_case_id;
  expect(firstCaseId).toBeTruthy();

  const comment = await apiJson<ReviewComment>(
    reviewerPage,
    'POST',
    `/admin/review/cases/${firstCaseId}/comments`,
    {
      severity: 'major',
      target_area: 'code',
      target_ref: '.github/workflows',
      body: feedbackBody,
    },
    201,
  );
  const rejected = await apiJson<Submission>(
    reviewerPage,
    'POST',
    `/admin/review/cases/${firstCaseId}/reject`,
    { summary: rejectionSummary },
  );
  expect(rejected).toMatchObject({ status: 'closed', decision: 'rejected' });

  await page.goto(`/#/my/plugins?submission=${submitted.id}`);
  const authorDialog = page.getByRole('dialog', { name: pluginName });
  await expect(authorDialog).toBeVisible();
  await expect(authorDialog.getByText('未通过', { exact: true }).first()).toBeVisible();
  await authorDialog.locator('aside nav').getByRole('button', { name: /^审核意见/ }).click();
  await authorDialog.getByRole('button', { name: /历史 1/ }).click();
  await expect(authorDialog.getByText(feedbackBody).first()).toBeVisible();
  await authorDialog.locator('aside nav').getByRole('button', { name: /^版本更新/ }).click();
  await expect(authorDialog.getByText(rejectionSummary)).toBeVisible();

  const reopened = await apiJson<Submission>(
    reviewerPage,
    'POST',
    `/admin/review/submissions/${submitted.id}/reopen`,
    { note: `E2E reopen for corrected Revision ${unique}` },
  );
  const reopenedCaseId = reopened.current_review_case_id;
  expect(reopened).toMatchObject({ status: 'in_review', decision: null });
  expect(reopenedCaseId).toBeTruthy();
  expect(reopenedCaseId).not.toBe(firstCaseId);

  await page.reload();
  await expect(authorDialog).toBeVisible();
  await authorDialog.locator('aside nav').getByRole('button', { name: /^版本更新/ }).click();
  await authorDialog.getByRole('button', { name: '提交新 Revision', exact: true }).click();
  await authorDialog.getByLabel('修复说明').fill(revisionNote);
  await authorDialog.getByLabel('分支或标签').fill(revisedCommit);
  await authorDialog.getByLabel('commit（代码更新时填写新 SHA）').fill(revisedCommit);

  const revisionResponsePromise = page.waitForResponse((response) =>
    response.request().method() === 'POST'
    && new URL(response.url()).pathname === `/api/v1/review/submissions/${submitted.id}/revision`,
  );
  await authorDialog.getByRole('button', { name: '确认提交新 Revision' }).click();
  const revisionResponse = await revisionResponsePromise;
  expect(revisionResponse.status(), await revisionResponse.text()).toBe(200);
  const revised = await revisionResponse.json() as Submission;
  expect(revised).toMatchObject({ status: 'submitted', decision: null });
  expect(revised.current_snapshot?.revision_number).toBe(2);
  expect(revised.current_snapshot?.resolved_commit).toBe(revisedCommit);
  expect(revised.current_review_case_id).toBeNull();

  const beforeRestart = await apiJson<SubmissionWorkspace>(
    page,
    'GET',
    `/review/submissions/${submitted.id}/workspace`,
  );
  expect(beforeRestart.overview.current_revision).toBe(2);
  expect(beforeRestart.feedback).toContainEqual(expect.objectContaining({
    id: comment.id,
    case_id: firstCaseId,
    revision_number: 1,
    disposition: 'historical',
    actionable: false,
  }));

  const secondReview = await apiJson<Submission>(
    reviewerPage,
    'POST',
    `/admin/review/submissions/${submitted.id}/start`,
    { note: `E2E review Revision 2 ${unique}` },
  );
  expect(secondReview).toMatchObject({ status: 'in_review', decision: null });
  expect(secondReview.current_review_case_id).toBeTruthy();
  expect(secondReview.current_review_case_id).not.toBe(firstCaseId);

  const finalDetail = await apiJson<Submission>(
    page,
    'GET',
    `/review/submissions/${submitted.id}`,
  );
  expect(finalDetail).toMatchObject({ status: 'in_review', decision: null });
  expect(finalDetail.current_snapshot?.revision_number).toBe(2);
  expect(finalDetail.current_review_case_id).toBe(secondReview.current_review_case_id);

  const oldCase = finalDetail.review_cases?.find((item) => item.id === firstCaseId);
  const newCase = finalDetail.review_cases?.find(
    (item) => item.id === secondReview.current_review_case_id,
  );
  const supersededReopenCase = finalDetail.review_cases?.find(
    (item) => item.id === reopenedCaseId,
  );
  expect(oldCase).toMatchObject({
    snapshot_id: submitted.current_snapshot_id,
    status: 'closed',
    decision: 'rejected',
    decision_summary: rejectionSummary,
  });
  expect(oldCase?.comments).toContainEqual(expect.objectContaining({ id: comment.id, body: feedbackBody }));
  expect(supersededReopenCase).toMatchObject({
    snapshot_id: submitted.current_snapshot_id,
    status: 'closed',
    decision: 'superseded',
    comments: [],
  });
  expect(newCase).toMatchObject({
    snapshot_id: revised.current_snapshot_id,
    status: 'open',
    decision: null,
    comments: [],
  });

  await reviewerContext.close();
});
