import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';

import { expect, type BrowserContext, type Page, test } from '@playwright/test';

import {
  apiJson,
  ensurePluginAdminReviewer,
  type LoginCredentials,
  loginThroughOry,
} from './market-auth-helpers';


type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  current_review_case_id: number | null;
};

type ReviewFinding = {
  id: number;
  body: string;
};

type Notification = {
  title: string;
  target_url: string | null;
};

type ConversationThread = {
  can_reply: boolean;
  messages: unknown[];
};

const accounts = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL = process.env.E2E_MARKET_API_URL ?? 'http://127.0.0.1:8000/api/v1';
const repositoryUrl = 'https://github.com/wislap/n.e.k.o_plugin_lifekit';
const repositoryCommit = 'a192683e68f10255f550b01d9d40cd35e3146ef0';
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.resolve(import.meta.dirname, '../../plugin_market.db');

function promoteDraftToSubmittedFixture(submissionId: number) {
  // This spec verifies the conversation UI, not GitHub repository resolution.
  // Promote the author-owned draft locally so GitHub availability cannot make
  // the focused reviewer/author browser contract flaky.
  const database = new DatabaseSync(databasePath);
  try {
    database.exec('PRAGMA busy_timeout=5000');
    const promoted = database.prepare(`
      UPDATE plugin_submissions
      SET status = 'SUBMITTED', submitted_at = CURRENT_TIMESTAMP,
          updated_at = CURRENT_TIMESTAMP
      WHERE id = ? AND status = 'DRAFT'
    `).run(submissionId);
    expect(promoted.changes).toBe(1);
  } finally {
    database.close();
  }
}

async function closeSubmissionIfOpen(page: Page, submissionId: number | null) {
  if (submissionId === null) return;
  const token = await page.evaluate(() => localStorage.getItem('token'));
  if (!token) return;
  const response = await page.context().request.post(
    `${API_BASE_URL}/review/submissions/${submissionId}/withdraw`,
    { headers: { authorization: `Bearer ${token}` } },
  );
  expect([200, 409]).toContain(response.status());
}

test('reviewer and author discuss one finding and the thread freezes with the submission', async ({
  browser,
  page,
}) => {
  test.setTimeout(120_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Finding conversation ${unique}`;
  const findingBody = `请解释配置文件中的权限声明 ${unique}`;
  const reviewerMessage = `这个问题只针对权限声明，请在这里回复 ${unique}`;
  const authorReply = `已确认权限用途，并补充了说明 ${unique}`;
  let submissionId: number | null = null;
  let reviewerContext: BrowserContext | null = null;

  await loginThroughOry(page, accounts.alice, '/my/plugins');
  try {
    const draft = await apiJson<Submission>(
      page,
      'POST',
      '/review/submissions/drafts',
      {
        repo_url: repositoryUrl,
        plugin_name: pluginName,
        plugin_slug: 'lifekit',
        description: `Finding conversation browser fixture ${unique}.`,
        short_description: 'One finding, one focused conversation.',
        zone_slug: 'function',
        tags: ['E2E'],
        submitted_ref: repositoryCommit,
        resolved_commit: repositoryCommit,
        commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
        metadata: { source: 'review_finding_conversation_e2e' },
      },
      201,
    );
    submissionId = draft.id;
    promoteDraftToSubmittedFixture(draft.id);
    const submitted = await apiJson<Submission>(
      page,
      'GET',
      `/review/submissions/${draft.id}`,
    );

    await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
    reviewerContext = await browser.newContext();
    const reviewerPage = await reviewerContext.newPage();
    await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
    const started = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${submitted.id}/start`,
      { note: 'Open the focused finding conversation.' },
    );
    const caseId = started.current_review_case_id;
    expect(caseId).toBeTruthy();

    await reviewerPage.goto(`/#/admin/review/workspace?submission=${submitted.id}`);
    await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();
    await reviewerPage.getByPlaceholder('添加审核意见…').fill(findingBody);
    const findingResponsePromise = reviewerPage.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname === `/api/v1/admin/review/cases/${caseId}/comments`
    ));
    await reviewerPage.getByRole('button', { name: '添加审核意见' }).click();
    const findingResponse = await findingResponsePromise;
    const findingResponseBody = await findingResponse.text();
    expect(findingResponse.status(), findingResponseBody).toBe(201);
    const finding = JSON.parse(findingResponseBody) as ReviewFinding;
    expect(finding.body).toBe(findingBody);
    await expect(reviewerPage.getByText(findingBody, { exact: true })).toBeVisible();
    const emptyThread = await apiJson<ConversationThread>(
      reviewerPage,
      'GET',
      `/admin/review/findings/${finding.id}/conversation`,
    );
    expect(emptyThread.can_reply).toBe(true);
    expect(emptyThread.messages).toEqual([]);

    await reviewerPage.getByRole('button', { name: '讨论（0）' }).click();
    const reviewerThread = reviewerPage.getByRole('dialog', { name: '审核意见讨论' });
    await expect(reviewerThread).toBeVisible();
    await expect(reviewerThread.getByText(findingBody, { exact: true })).toBeVisible();
    const reviewerComposer = reviewerThread.getByLabel('留言内容');
    await expect(reviewerComposer).toBeVisible();
    await reviewerComposer.fill(reviewerMessage);
    const reviewerMessageResponse = reviewerPage.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname
        === `/api/v1/admin/review/findings/${finding.id}/conversation/messages`
    ));
    await reviewerThread.getByRole('button', { name: '发送留言' }).click();
    expect((await reviewerMessageResponse).status()).toBe(201);
    await expect(reviewerThread.getByText(reviewerMessage, { exact: true })).toBeVisible();

    const notifications = await apiJson<Notification[]>(page, 'GET', '/notifications');
    const findingNotification = notifications.find((notification) => (
      notification.target_url
        === `/my/plugins?submission=${submitted.id}&section=feedback&finding=${finding.id}`
    ));
    expect(findingNotification).toBeDefined();
    expect(findingNotification?.title).toMatch(/审核意见|讨论/);

    await page.goto(`/#${findingNotification!.target_url}`);
    const authorDetail = page.getByRole('dialog', { name: pluginName });
    await expect(authorDetail).toBeVisible();
    await expect(authorDetail.getByText(findingBody, { exact: true }).last()).toBeVisible();
    await expect(authorDetail.getByText(reviewerMessage, { exact: true })).toBeVisible();
    await authorDetail.getByRole('button', { name: '回复', exact: true }).click();
    await authorDetail.getByLabel('留言内容').fill(authorReply);
    const authorReplyResponse = page.waitForResponse((response) => (
      response.request().method() === 'POST'
      && new URL(response.url()).pathname
        === `/api/v1/review/submissions/${submitted.id}/findings/${finding.id}/conversation/messages`
    ));
    await authorDetail.getByRole('button', { name: '发送留言' }).click();
    expect((await authorReplyResponse).status()).toBe(201);
    const authorReplyCard = authorDetail.locator('article').filter({ hasText: authorReply });
    await expect(authorReplyCard).toBeVisible();
    await expect(authorReplyCard.getByText(reviewerMessage, { exact: true })).toBeVisible();

    await reviewerPage.setViewportSize({ width: 1920, height: 1080 });
    await reviewerPage.goto(
      `/#/admin/review/workspace?submission=${submitted.id}&finding=${finding.id}`,
    );
    await reviewerPage.reload();
    const refreshedReviewerThread = reviewerPage.getByRole('dialog', {
      name: '审核意见讨论',
    });
    await expect(refreshedReviewerThread.getByText(authorReply, { exact: true })).toBeVisible();
    const sendMessageButton = refreshedReviewerThread.getByRole('button', {
      name: '发送留言',
    });
    for (const viewport of [
      { name: 'desktop-100', width: 1920, height: 1080 },
      { name: 'full-hd-150', width: 1280, height: 720 },
      { name: 'laptop-125', width: 1093, height: 614 },
      { name: 'full-hd-200', width: 960, height: 540 },
      { name: 'tablet', width: 768, height: 900 },
      { name: 'mobile', width: 390, height: 844 },
      { name: 'small-mobile', width: 320, height: 640 },
    ]) {
      await reviewerPage.setViewportSize(viewport);
      await sendMessageButton.scrollIntoViewIfNeeded();
      await expect(sendMessageButton).toBeVisible();
      await reviewerComposer.scrollIntoViewIfNeeded();
      await expect(reviewerComposer).toBeVisible();
      const overflow = await refreshedReviewerThread.evaluate((sheet) => {
        const sheetRect = sheet.getBoundingClientRect();
        const descendants = Array.from(sheet.querySelectorAll<HTMLElement>('*'));
        return {
          sheetScrollOverflow: sheet.scrollWidth - sheet.clientWidth,
          viewportRightOverflow: sheetRect.right - document.documentElement.clientWidth,
          descendantRightOverflow: Math.max(
            0,
            ...descendants.map((element) => (
              element.getBoundingClientRect().right - sheetRect.right
            )),
          ),
        };
      });
      expect(overflow, `review finding thread overflow at ${viewport.name}`).toEqual({
        sheetScrollOverflow: 0,
        viewportRightOverflow: 0,
        descendantRightOverflow: 0,
      });
    }

    await apiJson<Submission>(
      page,
      'POST',
      `/review/submissions/${submitted.id}/withdraw`,
    );
    await page.reload();
    await expect(page.getByRole('dialog', { name: pluginName })).toBeVisible();
    await expect(page.getByText('这次投稿已经结束，这条意见的留言仅供查看。')).toBeVisible();
    await expect(page.getByLabel('留言内容')).toHaveCount(0);

    await reviewerPage.reload();
    await expect(reviewerPage.getByRole('dialog', { name: '审核意见讨论' })).toBeVisible();
    await expect(reviewerPage.getByText('这次投稿已经结束，这条意见的留言仅供查看。')).toBeVisible();
    await expect(reviewerPage.getByLabel('留言内容')).toHaveCount(0);
  } finally {
    if (!page.isClosed()) await closeSubmissionIfOpen(page, submissionId);
    await reviewerContext?.close();
  }
});
