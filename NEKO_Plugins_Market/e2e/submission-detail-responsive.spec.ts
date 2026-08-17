import { expect, type Locator, type Page, type Route, test } from '@playwright/test';
import type { PluginSubmission, SubmissionWorkspace } from '../src/services/submissions';

const now = '2026-08-05T12:00:00Z';
const snapshot = {
  id: 101,
  submission_id: 42,
  revision_number: 1,
  repo_url: 'https://github.com/Project-N-E-K-O/n.e.k.o_plugin_responsive_workspace',
  repo_owner: 'Project-N-E-K-O',
  repo_name: 'n.e.k.o_plugin_responsive_workspace',
  submitted_ref: 'feature/keyboard-and-narrow-screen-workspace',
  resolved_commit: 'a'.repeat(40),
  commit_url: `https://github.com/Project-N-E-K-O/n.e.k.o_plugin_responsive_workspace/commit/${'a'.repeat(40)}`,
  license_name: 'MIT',
  plugin_name: 'ResponsiveWorkspacePluginWithAnIntentionallyLongUnbrokenNameForNarrowViewportCoverage',
  plugin_slug: 'responsive_workspace',
  description: 'A submission used to verify narrow-screen and keyboard behavior.',
  short_description: null,
  zone_slug: 'utility',
  tags: ['accessibility', 'responsive'],
  metadata: {},
  created_at: now,
};

const submission: PluginSubmission = {
  id: 42,
  plugin_id: 9001,
  author_id: 7,
  status: 'submitted',
  decision: 'approved',
  current_snapshot_id: snapshot.id,
  current_review_case_id: null,
  current_snapshot: snapshot,
  current_review_case: null,
  review_counts: { critical: 0, major: 0, minor: 0, nitpick: 0, unresolved: 0 },
  review_progress: {
    phase: 'checking',
    next_actor: 'system',
    title: '正在自动检查',
    description: 'Market 正在检查当前投稿。',
    automated_check: { execution_state: 'running', conclusion: null, finding_count: 0 },
  },
  created_at: now,
  updated_at: now,
  submitted_at: now,
  closed_at: null,
};

const workspace: SubmissionWorkspace = {
  submission,
  overview: {
    action_required: false,
    action_count: 0,
    automatic_action_count: 0,
    current_feedback_action_count: 0,
    automatic_attention_count: 0,
    unresolved_feedback_count: 0,
    current_revision: 1,
    next_actor: 'system',
    last_meaningful_at: now,
  },
  automated_review: {
    matrix: { snapshot_id: snapshot.id, commit_sha: snapshot.resolved_commit, checks: [] },
    evidence: null,
    finding_diff: null,
  },
  feedback: [],
  revisions: [{ snapshot, review_status: null, decision: null, decision_summary: null, unresolved_feedback_count: 0 }],
  activity: { raw_count: 0, total_raw_count: 0, has_more: false, next_cursor: null, groups: [] },
};

async function fulfillJson(route: Route, payload: unknown) {
  await route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(payload),
  });
}

async function expectNoHorizontalOverflow(page: Page, surface: Locator) {
  await expect.poll(async () => ({
    pageHasOverflow: await page.evaluate(() => (
      document.documentElement.scrollWidth > document.documentElement.clientWidth
    )),
    surfaceHasOverflow: await surface.evaluate((element) => (
      element.scrollWidth > element.clientWidth
    )),
  })).toEqual({ pageHasOverflow: false, surfaceHasOverflow: false });
}

async function prepareSubmissionScenario(
  page: Page,
  scenarioSubmission: PluginSubmission,
  scenarioWorkspace: SubmissionWorkspace,
  token: string,
  options: { failWorkspaceRefreshAfterWithdraw?: boolean } = {},
) {
  const conversationMessages: Array<Record<string, unknown>> = [];
  let currentSubmission = scenarioSubmission;
  let currentWorkspace = scenarioWorkspace;
  let withdrawn = false;
  await page.addInitScript(({ sessionToken }) => {
    localStorage.setItem('neko.market.locale', 'zh-CN');
    localStorage.setItem('oryAuthSessionSource', 'ory-hydra-pkce');
    localStorage.setItem('token', sessionToken);
  }, { sessionToken: token });
  await page.route('http://localhost:8000/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/v1/auth/me') {
      await fulfillJson(route, {
        id: 7,
        username: 'responsive-author',
        display_name: 'Responsive Author',
        is_active: true,
        email_verified: true,
        permissions: [],
        created_at: now,
        updated_at: now,
      });
      return;
    }
    if (path === '/api/v1/admin/permissions/users/me') {
      await fulfillJson(route, { user_id: 7, username: 'responsive-author', permissions: [] });
      return;
    }
    if (path === '/api/v1/notifications/unread-count') {
      await fulfillJson(route, { count: 0 });
      return;
    }
    if (path === '/api/v1/review/submissions/mine') {
      await fulfillJson(route, { items: [currentSubmission], total: 1, page: 1, page_size: 100, pages: 1 });
      return;
    }
    if (path === '/api/v1/review/submissions/42/workspace') {
      if (withdrawn && options.failWorkspaceRefreshAfterWithdraw) {
        await route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'workspace refresh unavailable' }),
        });
        return;
      }
      await fulfillJson(route, currentWorkspace);
      return;
    }
    if (path === '/api/v1/review/submissions/42/withdraw' && route.request().method() === 'POST') {
      currentSubmission = { ...currentSubmission, status: 'closed', closed_at: now };
      currentWorkspace = { ...currentWorkspace, submission: currentSubmission };
      withdrawn = true;
      await fulfillJson(route, currentSubmission);
      return;
    }
    if (path === '/api/v1/review/submissions/42/conversation') {
      await fulfillJson(route, {
        messages: conversationMessages,
        next_cursor: null,
        can_reply: ['submitted', 'in_review'].includes(currentSubmission.status),
        can_moderate: false,
      });
      return;
    }
    if (path === '/api/v1/review/submissions/42/conversation/messages') {
      const payload = route.request().postDataJSON() as {
        body: string;
        reply_to_id?: number;
      };
      const message = {
        id: conversationMessages.length + 1,
        author: {
          id: 7,
          username: 'responsive-author',
          display_name: 'Responsive Author',
          avatar_url: null,
        },
        reply_to: null,
        body: payload.body,
        format: 'plain',
        is_hidden: false,
        created_at: now,
        can_hide: false,
        can_unhide: false,
      };
      conversationMessages.push(message);
      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify(message),
      });
      return;
    }
    await route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"not mocked"}' });
  });
}

test('submission detail stays within narrow viewports and restores opener focus', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 900 });
  await prepareSubmissionScenario(page, submission, workspace, 'responsive-e2e-token');

  await page.goto('/#/my/plugins');
  const submissionCard = page.locator('article').filter({ hasText: snapshot.plugin_name });
  const detailButton = submissionCard.getByRole('button', { name: '查看详情' });
  await expect(detailButton).toBeVisible();
  await expect(submissionCard.getByRole('link', { name: '发布新版本' })).toBeVisible();
  await expect(submissionCard.getByRole('link', { name: '查看插件页' })).toBeVisible();
  await expectNoHorizontalOverflow(page, submissionCard);
  await detailButton.click();

  const detailDialog = page.getByRole('dialog');
  await expect(detailDialog).toBeVisible();
  for (const width of [320, 390, 768]) {
    await page.setViewportSize({ width, height: 900 });
    await expectNoHorizontalOverflow(page, detailDialog);
  }

  await page.setViewportSize({ width: 320, height: 900 });
  for (const section of ['概览', '自动检查 -', '审核意见 0', '审核沟通', '历次稿件 1', '活动记录 0']) {
    const sectionButton = detailDialog.getByRole('button', { name: section, exact: true });
    await sectionButton.click();
    await expect(sectionButton).toBeFocused();
    await expectNoHorizontalOverflow(page, detailDialog);
  }

  await page.keyboard.press('Escape');
  await expect(detailDialog).toBeHidden();
  await expect(detailButton).toBeFocused();
});

test('author review conversation uses the shared message composer inside submission detail', async ({ page }) => {
  await prepareSubmissionScenario(page, submission, workspace, 'conversation-e2e-token');
  await page.goto('/#/my/plugins');
  await page.locator('article').filter({ hasText: snapshot.plugin_name })
    .getByRole('button', { name: '查看详情' }).click();

  const detailDialog = page.getByRole('dialog');
  await detailDialog.getByRole('button', { name: '审核沟通', exact: true }).click();
  await expect(detailDialog.getByText('仅插件作者和审核员可见')).toBeVisible();
  await detailDialog.getByLabel('留言内容').fill('我已经补充了安装步骤，请帮忙确认。');
  await detailDialog.getByRole('button', { name: '发送留言' }).click();
  await expect(detailDialog.getByText('我已经补充了安装步骤，请帮忙确认。')).toBeVisible();
});

test('terminal submission keeps review conversation visible but read only', async ({ page }) => {
  const closedSubmission: PluginSubmission = {
    ...submission,
    status: 'closed',
    closed_at: now,
  };
  const closedWorkspace: SubmissionWorkspace = {
    ...workspace,
    submission: closedSubmission,
  };
  await prepareSubmissionScenario(page, closedSubmission, closedWorkspace, 'closed-conversation-e2e-token');
  await page.goto('/#/my/plugins');
  await page.locator('article').filter({ hasText: snapshot.plugin_name })
    .getByRole('button', { name: '查看详情' }).click();

  const detailDialog = page.getByRole('dialog');
  await detailDialog.getByRole('button', { name: '审核沟通', exact: true }).click();
  await expect(detailDialog.getByText('这次投稿已经结束，历史沟通仅供查看。')).toBeVisible();
  await expect(detailDialog.getByLabel('留言内容')).toHaveCount(0);
});

test('withdrawing while review conversation is open refreshes it to read only', async ({ page }) => {
  await prepareSubmissionScenario(
    page,
    submission,
    workspace,
    'withdraw-conversation-e2e-token',
    { failWorkspaceRefreshAfterWithdraw: true },
  );
  await page.goto('/#/my/plugins');
  await page.locator('article').filter({ hasText: snapshot.plugin_name })
    .getByRole('button', { name: '查看详情' }).click();

  const detailDialog = page.getByRole('dialog');
  await detailDialog.getByRole('button', { name: '审核沟通', exact: true }).click();
  await expect(detailDialog.getByLabel('留言内容')).toBeVisible();
  await detailDialog.getByRole('button', { name: '撤回', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: '确认撤回' }).click();

  await expect(detailDialog.getByText('这次投稿已经结束，历史沟通仅供查看。')).toBeVisible();
  await expect(detailDialog.getByLabel('留言内容')).toHaveCount(0);
});

test('nonstandard verification does not tell the author to change or resubmit code', async ({ page }) => {
  const contractProgress = {
    phase: 'system_attention',
    next_actor: 'reviewer',
    title: '标准验证接入不完整',
    description: 'Workflow 已运行，但没有调用 N.E.K.O 标准验证器。',
    diagnostic_code: 'workflow_not_standard',
    automated_check: { execution_state: 'idle', conclusion: 'failed', finding_count: 0 },
  };
  const contractCheck = {
    check_id: 'plugin.verify',
    label: 'GitHub Actions 验证',
    category: 'verification',
    required: true,
    blocking: true,
    waivable: true,
    execution_state: 'idle',
    conclusion: 'failed',
    finding_count: 0,
    diagnostic_code: 'workflow_not_standard',
    diagnostic_message: 'Workflow 已运行，但没有调用 N.E.K.O 标准验证器。',
  };
  const contractSubmission = { ...submission, review_progress: contractProgress };
  const contractWorkspace = {
    ...workspace,
    submission: contractSubmission,
    overview: {
      ...workspace.overview,
      action_required: false,
      action_count: 0,
      automatic_action_count: 0,
      automatic_attention_count: 1,
      next_actor: 'reviewer',
    },
    automated_review: {
      ...workspace.automated_review,
      matrix: {
        snapshot_id: snapshot.id,
        commit_sha: snapshot.resolved_commit,
        checks: [contractCheck],
      },
    },
  };

  await prepareSubmissionScenario(
    page,
    contractSubmission,
    contractWorkspace,
    'review-status-e2e-token',
  );

  await page.goto('/#/my/plugins');
  const submissionCard = page.locator('article').filter({ hasText: snapshot.plugin_name });
  await expect(submissionCard).not.toContainText('轮到你处理');
  await submissionCard.getByRole('button', { name: '查看详情' }).click();

  const detailDialog = page.getByRole('dialog');
  await expect(detailDialog.getByRole('heading', { name: '自动检查配置需要更新' })).toBeVisible();
  await expect(detailDialog).toContainText('作者暂时不用修改代码或重复提交');
  await expect(detailDialog.getByRole('button', { name: '查看需要处理的内容' })).toHaveCount(0);
  await expect(detailDialog.getByRole('button', { name: '检查仓库并重新读取' })).toHaveCount(0);
  await expect(detailDialog).not.toContainText('Coding Agent');

  await detailDialog.getByRole('button', { name: '自动检查 1', exact: true }).click();
  const technicalDetails = detailDialog.getByText('技术诊断详情', { exact: true });
  await expect(technicalDetails).toBeVisible();
  await technicalDetails.click();
  await expect(detailDialog).toContainText(
    'Workflow 已运行，但没有调用 N.E.K.O 标准验证器。',
  );
});
