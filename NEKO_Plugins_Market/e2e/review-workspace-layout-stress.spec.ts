import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import path from 'node:path';

import { expect, type BrowserContext, type Locator, type Page, test } from '@playwright/test';

import {
  apiJson,
  ensurePluginAdminReviewer,
  loginThroughOry,
} from './market-auth-helpers';


type Submission = {
  id: number;
  status: 'draft' | 'submitted' | 'in_review' | 'closed';
  current_review_case_id: number | null;
};

const accounts = {
  alice: { email: 'alice@neko-demo.com', password: 'password123' },
  reviewer: { email: 'reviewer@neko-demo.com', password: 'password123' },
  root: { email: 'root@example.com', password: 'password' },
};

const repositoryUrl = 'https://github.com/wislap/n.e.k.o_plugin_lifekit';
const repositoryCommit = 'a192683e68f10255f550b01d9d40cd35e3146ef0';
const databasePath = process.env.E2E_MARKET_DATABASE_PATH
  ?? path.resolve(import.meta.dirname, '../../plugin_market.db');

const viewportCases = [
  { name: 'desktop-100', width: 1600, height: 900 },
  { name: 'full-hd-125', width: 1536, height: 864 },
  { name: 'full-hd-150', width: 1280, height: 720 },
  { name: 'laptop-125', width: 1093, height: 614 },
  { name: 'full-hd-200', width: 960, height: 540 },
  { name: 'tablet-portrait', width: 768, height: 900 },
  { name: 'mobile', width: 390, height: 844 },
  { name: 'small-mobile', width: 320, height: 640 },
] as const;

function promoteDraftToSubmittedFixture(submissionId: number) {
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
  if (submissionId === null || page.isClosed()) return;
  const token = await page.evaluate(() => localStorage.getItem('token'));
  if (!token) return;
  const response = await page.context().request.post(
    `http://127.0.0.1:8000/api/v1/review/submissions/${submissionId}/withdraw`,
    { headers: { authorization: `Bearer ${token}` } },
  );
  expect([200, 409]).toContain(response.status());
}

async function expectNoHorizontalOverflow(page: Page, surface: Locator, label: string) {
  const measurement = await surface.evaluate((element) => {
    const surfaceRect = element.getBoundingClientRect();
    const descendants = Array.from(element.querySelectorAll<HTMLElement>('*'));
    const isInsideExplicitHorizontalScroller = (descendant: HTMLElement) => {
      let ancestor = descendant.parentElement;
      while (ancestor && ancestor !== element) {
        const overflowX = window.getComputedStyle(ancestor).overflowX;
        if (overflowX === 'auto' || overflowX === 'scroll') return true;
        ancestor = ancestor.parentElement;
      }
      return false;
    };
    const descendantScrollMeasurements = descendants.map((descendant) => {
      const style = window.getComputedStyle(descendant);
      const overflow = descendant.closest('.sr-only') !== null
        || style.overflowX === 'auto'
        || style.overflowX === 'scroll'
        || style.textOverflow === 'ellipsis'
        ? 0
        : descendant.scrollWidth - descendant.clientWidth;
      return { descendant, overflow };
    });
    const worstDescendant = descendantScrollMeasurements.reduce(
      (worst, current) => current.overflow > worst.overflow ? current : worst,
      { descendant: element, overflow: 0 },
    );
    return {
      pageOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      surfaceOverflow: element.scrollWidth - element.clientWidth,
      descendantOverflow: Math.max(
        0,
        ...descendants.map((descendant) => (
          isInsideExplicitHorizontalScroller(descendant)
            ? 0
            : descendant.getBoundingClientRect().right - surfaceRect.right
        )),
      ),
      descendantScrollOverflow: Math.max(
        0,
        worstDescendant.overflow,
      ),
      overflowingDescendant: worstDescendant.overflow > 0
        ? `${worstDescendant.descendant.tagName.toLowerCase()}.${worstDescendant.descendant.className} :: ${(worstDescendant.descendant.textContent ?? '').slice(0, 120)}`
        : null,
    };
  });
  expect(measurement, label).toEqual({
    pageOverflow: 0,
    surfaceOverflow: 0,
    descendantOverflow: 0,
    descendantScrollOverflow: 0,
    overflowingDescendant: null,
  });
}

test('review workspace remains usable across window, zoom, and long-content pressure', async ({
  browser,
  page,
}) => {
  test.setTimeout(120_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `布局压力测试插件-${'VeryLongUnbrokenPluginName'.repeat(2)}-${unique}`;
  const targetRef = `src/${'deeply-nested-unbroken-segment-'.repeat(8)}plugin_runtime.py`;
  const findingBody = `请核对这个连续标识符是否会撑破审核意见卡片：${'UNBROKEN_REVIEW_FINDING_'.repeat(12)}${unique}`;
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
        description: `Long-content review layout fixture ${'description '.repeat(20)}`,
        short_description: `Review workspace pressure fixture ${unique}`,
        zone_slug: 'function',
        tags: ['E2E', 'layout-pressure'],
        submitted_ref: repositoryCommit,
        resolved_commit: repositoryCommit,
        commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
        metadata: { source: 'review_workspace_layout_stress' },
      },
      201,
    );
    submissionId = draft.id;
    promoteDraftToSubmittedFixture(draft.id);

    await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
    reviewerContext = await browser.newContext();
    const reviewerPage = await reviewerContext.newPage();
    await loginThroughOry(reviewerPage, accounts.reviewer, '/admin');
    const started = await apiJson<Submission>(
      reviewerPage,
      'POST',
      `/admin/review/submissions/${draft.id}/start`,
      { note: `Layout stress review ${unique}` },
    );
    expect(started.current_review_case_id).toBeTruthy();
    await apiJson(
      reviewerPage,
      'POST',
      `/admin/review/cases/${started.current_review_case_id}/comments`,
      {
        severity: 'major',
        target_area: 'code',
        target_ref: targetRef,
        body: findingBody,
      },
      201,
    );

    await reviewerPage.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
    await reviewerPage.goto(`/#/admin/review/workspace?submission=${draft.id}`);
    await expect(reviewerPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
    await expect(reviewerPage.getByRole('heading', { name: pluginName })).toBeVisible();
    await expect(reviewerPage.getByText(findingBody, { exact: true })).toBeVisible();

    const search = reviewerPage.getByPlaceholder('搜索插件、仓库…');
    const workspaceGrid = search.locator(
      'xpath=ancestor::div[contains(concat(" ", normalize-space(@class), " "), " grid ")][1]',
    );
    const panels = workspaceGrid.locator(':scope > aside, :scope > section');
    await expect(panels).toHaveCount(3);
    const detailPanel = panels.nth(1);
    const findingsPanel = panels.nth(2);

    const failures: Array<Record<string, unknown>> = [];
    for (const viewport of viewportCases) {
      await reviewerPage.setViewportSize({ width: viewport.width, height: viewport.height });
      await reviewerPage.evaluate(() => window.scrollTo(0, 0));

      const measurement = await workspaceGrid.evaluate((grid) => {
        const panelRects = Array.from(grid.children).map((panel) => {
          const rect = panel.getBoundingClientRect();
          const overflowingDescendants = Array.from(panel.querySelectorAll<HTMLElement>('*'))
            .map((element) => ({
              element,
              overflow: element.scrollWidth - element.clientWidth,
            }))
            .filter(({ overflow }) => overflow > 1)
            .sort((left, right) => right.overflow - left.overflow);
          const worstOverflow = overflowingDescendants[0];
          return {
            width: Math.round(rect.width),
            left: Math.round(rect.left),
            right: Math.round(rect.right),
            top: Math.round(rect.top),
            bottom: Math.round(rect.bottom),
            overflow: panel.scrollWidth - panel.clientWidth,
            overflowingDescendant: worstOverflow
              ? `${worstOverflow.element.tagName.toLowerCase()}.${worstOverflow.element.className} :: ${(worstOverflow.element.textContent ?? '').slice(0, 120)}`
              : null,
          };
        });
        const documentElement = document.documentElement;
        return {
          viewportWidth: documentElement.clientWidth,
          gridWidth: Math.round(grid.getBoundingClientRect().width),
          documentOverflow: documentElement.scrollWidth - documentElement.clientWidth,
          gridOverflow: grid.scrollWidth - grid.clientWidth,
          panelRects,
        };
      });

      const panelWidths = measurement.panelRects.map((panel) => panel.width);
      const panelsFillSingleColumn = viewport.width < 768
        && panelWidths.every((width) => width >= measurement.gridWidth - 1);
      const panelsMeetWideMinimums = viewport.width >= 768
        && panelWidths[0] >= 240
        && panelWidths[1] >= 360
        && panelWidths[2] >= 280;
      const unusable = measurement.documentOverflow > 1
        || measurement.gridOverflow > 1
        || measurement.panelRects.some((panel) => panel.overflow > 1)
        || (!panelsFillSingleColumn && !panelsMeetWideMinimums);
      if (unusable) failures.push({ viewport, ...measurement });

      const detailHeading = detailPanel.getByRole('heading', { name: pluginName });
      await detailHeading.scrollIntoViewIfNeeded();
      await expect(detailHeading).toBeVisible();
      const findingText = findingsPanel.getByText(findingBody, { exact: true });
      await findingText.scrollIntoViewIfNeeded();
      await expect(findingText).toBeVisible();
      await expectNoHorizontalOverflow(
        reviewerPage,
        findingsPanel,
        `reviewer findings panel overflow at ${viewport.name}`,
      );
    }
    expect(failures, 'review workspace unusable viewport measurements').toEqual([]);

    await page.goto(`/#/my/plugins?submission=${draft.id}`);
    const authorDetail = page.getByRole('dialog', { name: pluginName });
    await expect(authorDetail).toBeVisible();
    const feedbackTab = authorDetail.getByRole('button', { name: '审核意见 1', exact: true });
    await feedbackTab.click();
    await expect(authorDetail.getByText(findingBody, { exact: true }).last()).toBeVisible();
    for (const viewport of viewportCases.slice(2)) {
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      await feedbackTab.scrollIntoViewIfNeeded();
      await expect(feedbackTab).toBeVisible();
      await expectNoHorizontalOverflow(
        page,
        authorDetail,
        `author review detail overflow at ${viewport.name}`,
      );
    }
  } finally {
    await closeSubmissionIfOpen(page, submissionId);
    await reviewerContext?.close();
  }
});
