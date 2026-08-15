import { expect, type Browser, type Page, test } from '@playwright/test';

import { ensurePluginAdminReviewer } from './market-auth-helpers';

type DemoAccount = {
  email: string;
  password: string;
};

const accounts = {
  alice: {
    email: 'alice@neko-demo.com',
    password: 'password123',
  },
  bob: {
    email: 'bob@neko-demo.com',
    password: 'password123',
  },
  pending: {
    email: 'pending@neko-demo.com',
    password: 'password123',
  },
  reviewer: {
    email: 'reviewer@neko-demo.com',
    password: 'password123',
  },
  root: {
    email: 'root@example.com',
    password: 'password',
  },
} satisfies Record<string, DemoAccount>;

const repositoryFixtureUrl = 'https://github.com/wislap/n.e.k.o_plugin_e2e_manual_demo';

async function submitOryLogin(page: Page, account: DemoAccount) {
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page.locator('input[name="identifier"], input[name="traits.email"], input[type="email"]').first().fill(account.email);
  await page.locator('input[name="password"], input[type="password"]').first().fill(account.password);
  await page.locator('form').first().locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname !== '/auth');
  if (new URL(page.url()).pathname === '/oauth2/consent') {
    await page.getByRole('button', { name: /确认授权|Allow access/i }).click();
  }
}

async function loginThroughOry(page: Page, account: DemoAccount, next = '/my/plugins') {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', {
    name: /继续(?:登录|授权)|Continue to (?:sign in|authorize)/i,
  }).click();
  await submitOryLogin(page, account);
  await expect(page).toHaveURL(new RegExp(`#${next.replace(/\//g, '\\/')}`));
  await expect.poll(
    () => page.evaluate(() => localStorage.getItem('token')),
    { message: 'Market access token should be stored after Ory callback' },
  ).toBeTruthy();
}

async function loginAdminThroughOry(browser: Browser, account: DemoAccount) {
  const page = await browser.newPage();
  await page.goto('/#/admin/login');
  await page.getByRole('button', {
    name: /继续(?:登录|授权)|Continue to (?:log in|sign in|authorize)/i,
  }).click();
  await submitOryLogin(page, account);
  await expect(page).toHaveURL(/#\/admin$/);
  await expect(page.getByRole('heading', { name: /仪表盘|Dashboard/i })).toBeVisible();
  return page;
}

async function fillUploadForm(page: Page, pluginName: string) {
  await page.getByLabel('仓库 URL').fill(repositoryFixtureUrl);
  await page.getByLabel('插件名称').fill(pluginName);
  await page.getByLabel('简介').fill('End to end submission for the Ory review workspace.');
  await page.getByRole('combobox').click();
  await page.getByRole('option', { name: '功能区' }).click();
  await page.getByRole('button', { name: '工具' }).click();
}

test('marketplace only shows approved seeded plugins', async ({ page }) => {
  await page.goto('/#/plugins');

  await expect(page.getByRole('heading', { name: '所有插件' })).toBeVisible();
  await expect(page.getByText('天气提醒助手')).toBeVisible();
  await expect(page.getByText('游戏资料查询')).toBeVisible();

  await expect(page.getByText('音乐点歌面板')).toHaveCount(0);
  await expect(page.getByText('不安全命令执行测试')).toHaveCount(0);
  await expect(page.getByText('旧版翻译助手')).toHaveCount(0);
});

test('published plugin comments support public reading, replies, and admin moderation', async ({ browser, page }) => {
  test.setTimeout(90_000);
  await loginThroughOry(page, accounts.bob, '/plugins');
  await page.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await page.reload();
  await page.getByRole('link', { name: '天气提醒助手' }).click();
  await page.getByRole('tab', { name: '评论' }).click();

  await page.getByLabel('留言内容').fill('重启后提醒仍然保留，使用体验不错。');
  await page.getByRole('button', { name: '发送留言' }).click();
  const firstComment = page.locator('article').filter({
    hasText: '重启后提醒仍然保留，使用体验不错。',
  });
  await expect(firstComment).toBeVisible();
  await firstComment.getByRole('button', { name: '回复' }).click();
  await page.getByLabel('留言内容').fill('补充：当前使用的是稳定版。');
  await page.getByRole('button', { name: '发送留言' }).click();
  await expect(page.getByText('补充：当前使用的是稳定版。')).toBeVisible();
  await expect(page.getByText('回复 bob')).toBeVisible();

  const commentsUrl = page.url();
  const anonymousContext = await browser.newContext();
  const anonymousPage = await anonymousContext.newPage();
  await anonymousPage.goto(commentsUrl);
  await expect(anonymousPage.getByText('重启后提醒仍然保留，使用体验不错。').first()).toBeVisible();
  await expect(anonymousPage.getByText('补充：当前使用的是稳定版。')).toBeVisible();

  await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
  const adminContext = await browser.newContext();
  const adminPage = await adminContext.newPage();
  await loginThroughOry(adminPage, accounts.reviewer, '/plugins');
  await adminPage.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await adminPage.goto(commentsUrl);
  const moderatedComment = adminPage.locator('article').filter({
    hasText: '重启后提醒仍然保留，使用体验不错。',
  }).first();
  await moderatedComment.getByRole('button', { name: /隐藏|Hide/i }).click();
  await expect(moderatedComment.getByRole('button', { name: /恢复|Restore/i })).toBeVisible();

  await anonymousPage.reload();
  await expect(anonymousPage.getByText(/这条留言已被管理员隐藏|hidden by an administrator/i).first()).toBeVisible();
  await expect(anonymousPage.getByText('重启后提醒仍然保留，使用体验不错。')).toHaveCount(0);

  await moderatedComment.getByRole('button', { name: /恢复|Restore/i }).click();
  await anonymousPage.reload();
  await expect(anonymousPage.getByText('重启后提醒仍然保留，使用体验不错。').first()).toBeVisible();
  await anonymousContext.close();
  await adminContext.close();
});

test('plugin issue supports public reading, lifecycle, notification links, and moderation', async ({ browser, page }) => {
  test.setTimeout(90_000);
  await loginThroughOry(page, accounts.bob, '/plugins');
  await page.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await page.reload();
  await page.getByRole('link', { name: '天气提醒助手' }).click();

  await page.getByRole('tab', { name: 'Issue' }).click();
  await page.getByRole('button', { name: '已关闭' }).click();
  await page.getByRole('button', { name: '新建 Issue' }).click();
  await page.getByLabel('Issue 标题').fill('天气提醒在重启后没有恢复');
  await page.getByLabel('问题描述').fill('重新启动 N.E.K.O 后需要再次开启提醒。');

  const createRequestIds: string[] = [];
  let loseFirstCommittedResponse = true;
  await page.route('**/api/v1/plugins/*/issues', async (route) => {
    if (route.request().method() !== 'POST') {
      await route.continue();
      return;
    }
    const payload = route.request().postDataJSON() as { client_request_id: string };
    createRequestIds.push(payload.client_request_id);
    if (!loseFirstCommittedResponse) {
      await route.continue();
      return;
    }
    loseFirstCommittedResponse = false;
    const committed = await route.fetch();
    expect(committed.status(), await committed.text()).toBe(201);
    await route.abort('connectionreset');
  });

  const submitIssue = page.getByRole('button', { name: '提交 Issue' });
  await submitIssue.click();
  await expect(page.getByText(/网络请求失败|Issue 创建失败/)).toBeVisible();
  await expect(submitIssue).toBeEnabled();
  await submitIssue.click();

  await expect(page.getByRole('heading', { name: '天气提醒在重启后没有恢复' })).toBeVisible();
  await page.getByRole('button', { name: '返回 Issue 列表' }).click();
  await expect(page.getByText('天气提醒在重启后没有恢复')).toBeVisible();
  await page.getByRole('button', { name: /天气提醒在重启后没有恢复/ }).click();
  expect(createRequestIds).toHaveLength(2);
  expect(createRequestIds[1]).toBe(createRequestIds[0]);
  const firstMessage = page.locator('article').filter({
    hasText: '重新启动 N.E.K.O 后需要再次开启提醒。',
  });
  await firstMessage.getByRole('button', { name: '回复' }).click();
  await expect(page.getByText('回复 bob')).toBeVisible();
  await page.getByLabel('回复内容').fill('补充：当前使用的是最新稳定版。');
  await expect(page.getByLabel('回复内容')).toHaveAttribute('maxlength', '10000');

  const replyRequestIds: string[] = [];
  let failFirstReply = true;
  await page.route('**/api/v1/plugins/*/issues/*/messages', async (route) => {
    if (route.request().method() !== 'POST') {
      await route.continue();
      return;
    }
    const payload = route.request().postDataJSON() as { client_message_id: string };
    replyRequestIds.push(payload.client_message_id);
    if (failFirstReply) {
      failFirstReply = false;
      await route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"temporary"}' });
      return;
    }
    await route.continue();
  });
  await page.getByRole('button', { name: '发送回复' }).click();
  await expect(page.getByText(/回复失败|temporary/)).toBeVisible();
  await expect(page.getByLabel('回复内容')).toHaveValue('补充：当前使用的是最新稳定版。');
  await expect(page.getByText('回复 bob')).toBeVisible();
  await page.getByRole('button', { name: '发送回复' }).click();

  await expect(page.getByText('补充：当前使用的是最新稳定版。')).toBeVisible();
  await expect(page.getByText('回复 bob')).toBeVisible();
  expect(replyRequestIds).toHaveLength(2);
  expect(replyRequestIds[1]).toBe(replyRequestIds[0]);

  const issueUrl = page.url();
  const anonymousContext = await browser.newContext();
  const anonymousPage = await anonymousContext.newPage();
  await anonymousPage.goto(issueUrl);
  await expect(anonymousPage.getByRole('heading', { name: '天气提醒在重启后没有恢复' })).toBeVisible();
  await expect(anonymousPage.getByText('重新启动 N.E.K.O 后需要再次开启提醒。').first()).toBeVisible();

  await page.getByRole('button', { name: '关闭 Issue' }).click();
  await expect(page.getByText(/这个 Issue 已关闭/)).toBeVisible();
  await page.getByRole('button', { name: '重新打开' }).click();
  await expect(page.getByRole('button', { name: '关闭 Issue' })).toBeVisible();

  const authorContext = await browser.newContext();
  const authorPage = await authorContext.newPage();
  await loginThroughOry(authorPage, accounts.alice, '/plugins');
  await authorPage.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await authorPage.reload();
  await authorPage.getByRole('button', { name: /打开通知|Open notifications/ }).click();
  const issueNotification = authorPage.getByRole('menuitem').filter({
    hasText: '天气提醒在重启后没有恢复',
  });
  await expect(issueNotification.first()).toBeVisible();
  await issueNotification.first().click();
  await expect(authorPage.getByRole('heading', { name: '天气提醒在重启后没有恢复' })).toBeVisible();

  await ensurePluginAdminReviewer(browser, accounts.root, accounts.reviewer);
  const adminContext = await browser.newContext();
  const adminPage = await adminContext.newPage();
  await loginThroughOry(adminPage, accounts.reviewer, '/plugins');
  await adminPage.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await adminPage.goto(issueUrl);
  await adminPage.getByRole('button', { name: /隐藏整个 Issue|Hide entire issue/i }).click();
  await expect(adminPage.getByRole('button', { name: /恢复整个 Issue|Restore entire issue/i })).toBeVisible();

  await authorPage.goto('/#/plugins');
  await authorPage.getByRole('button', { name: /打开通知|Open notifications/ }).click();
  const redactedNotification = authorPage.getByRole('menuitem').filter({
    hasText: /Issue 已被管理员隐藏|Issue hidden by an administrator/i,
  });
  await expect(redactedNotification.first()).toBeVisible();
  await expect(redactedNotification.first()).not.toContainText('天气提醒在重启后没有恢复');

  await anonymousPage.reload();
  await expect(anonymousPage.getByRole('heading', {
    name: /该 Issue 已被管理员隐藏|This issue was hidden by an administrator/i,
  })).toBeVisible();
  await expect(anonymousPage.getByText('重新启动 N.E.K.O 后需要再次开启提醒。')).toHaveCount(0);
  await expect(anonymousPage.getByText(
    /这条留言已被管理员隐藏|This message was hidden by an administrator/i,
  ).first()).toBeVisible();

  await adminPage.getByRole('button', { name: /恢复整个 Issue|Restore entire issue/i }).click();
  await expect(adminPage.getByRole('heading', { name: '天气提醒在重启后没有恢复' })).toBeVisible();
  await Promise.all([
    anonymousContext.close(),
    authorContext.close(),
    adminContext.close(),
  ]);
});

test('issue list pagination appends the next cursor page', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  const actor = { id: 1, username: 'reader', display_name: 'Reader', avatar_url: null };
  const summary = (id: number, title: string) => ({
    id,
    plugin_id: 1,
    title,
    state: 'open',
    is_hidden: false,
    author: actor,
    message_count: 1,
    last_message_at: '2026-08-15T00:00:00',
    created_at: '2026-08-15T00:00:00',
    updated_at: '2026-08-15T00:00:00',
    capabilities: {
      can_reply: false,
      can_close: false,
      can_reopen: false,
      can_moderate: false,
      can_hide: false,
      can_unhide: false,
    },
  });
  await page.route(/\/api\/v1\/plugins\/[^/]+\/issues(?:\/[^?]+)?(?:\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const url = new URL(route.request().url());
    if (!url.pathname.endsWith('/issues')) return route.continue();
    const nextPage = url.searchParams.has('before_id');
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify(nextPage
        ? { items: [summary(1, '分页中的较早 Issue')], next_cursor: null, can_create: false }
        : { items: [summary(2, '第一页 Issue')], next_cursor: 2, can_create: false }),
    });
  });

  await page.goto('/#/plugins');
  await page.getByRole('link', { name: '天气提醒助手' }).click();
  await page.getByRole('tab', { name: 'Issue' }).click();
  await expect(page.getByText('第一页 Issue')).toBeVisible();
  await page.getByRole('button', { name: '加载更多 Issue' }).click();
  await expect(page.getByText('分页中的较早 Issue')).toBeVisible();
  await expect(page.getByText('第一页 Issue')).toBeVisible();
});

test('late issue-list response cannot overwrite the selected filter', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  const actor = { id: 1, username: 'reader', display_name: 'Reader', avatar_url: null };
  const summary = (id: number, title: string, state: 'open' | 'closed') => ({
    id,
    plugin_id: 1,
    title,
    state,
    is_hidden: false,
    author: actor,
    message_count: 1,
    last_message_at: '2026-08-15T00:00:00',
    created_at: '2026-08-15T00:00:00',
    updated_at: '2026-08-15T00:00:00',
    capabilities: {
      can_reply: false,
      can_close: false,
      can_reopen: false,
      can_moderate: false,
      can_hide: false,
      can_unhide: false,
    },
  });
  let releaseOpen: (() => void) | undefined;
  const openGate = new Promise<void>((resolve) => { releaseOpen = resolve; });
  await page.route('**/api/v1/plugins/*/issues*', async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const url = new URL(route.request().url());
    if (!url.pathname.endsWith('/issues')) return route.continue();
    if (url.searchParams.get('state') === 'open') {
      await openGate;
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({ items: [summary(2, '迟到的进行中 Issue', 'open')], next_cursor: null, can_create: false }),
      });
      return;
    }
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ items: [summary(1, '当前已关闭 Issue', 'closed')], next_cursor: null, can_create: false }),
    });
  });

  await page.goto('/#/plugins');
  await page.getByRole('link', { name: '天气提醒助手' }).click();
  await page.getByRole('tab', { name: 'Issue' }).click();
  await page.getByRole('button', { name: '已关闭' }).click();
  await expect(page.getByText('当前已关闭 Issue')).toBeVisible();
  releaseOpen?.();
  await page.waitForTimeout(100);
  await expect(page.getByText('当前已关闭 Issue')).toBeVisible();
  await expect(page.getByText('迟到的进行中 Issue')).toHaveCount(0);
});

test('late issue-detail response cannot replace the issue opened afterwards', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  const actor = { id: 1, username: 'reader', display_name: 'Reader', avatar_url: null };
  const capabilities = {
    can_reply: true,
    can_close: false,
    can_reopen: false,
    can_moderate: false,
    can_hide: false,
    can_unhide: false,
  };
  const summary = (id: number, title: string) => ({
    id,
    plugin_id: 1,
    title,
    state: 'open',
    is_hidden: false,
    author: actor,
    message_count: 1,
    last_message_at: '2026-08-15T00:00:00',
    created_at: '2026-08-15T00:00:00',
    updated_at: '2026-08-15T00:00:00',
    capabilities,
  });
  const detail = (id: number, title: string) => ({
    ...summary(id, title),
    messages: [{
      id,
      author: actor,
      reply_to: null,
      body: `${title} 正文`,
      format: 'plain',
      is_hidden: false,
      created_at: '2026-08-15T00:00:00',
      can_hide: false,
      can_unhide: false,
    }],
    next_message_cursor: null,
  });
  let releaseFirst: (() => void) | undefined;
  const firstGate = new Promise<void>((resolve) => { releaseFirst = resolve; });
  let replyStarted = false;
  let releaseReply: (() => void) | undefined;
  const replyGate = new Promise<void>((resolve) => { releaseReply = resolve; });
  await page.route(/\/api\/v1\/plugins\/[^/]+\/issues(?:\/[^?]+)?(?:\?.*)?$/, async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === 'POST' && url.pathname.endsWith('/issues/9002/messages')) {
      replyStarted = true;
      await replyGate;
      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 9900,
          author: actor,
          reply_to: null,
          body: '不应写入另一条 Issue 的迟到回复',
          format: 'plain',
          is_hidden: false,
          created_at: '2026-08-15T00:00:00',
          can_hide: false,
          can_unhide: false,
        }),
      });
      return;
    }
    if (route.request().method() !== 'GET') return route.continue();
    if (url.pathname.endsWith('/issues')) {
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({
          items: [summary(9002, '先点击但返回较慢'), summary(9001, '后点击且应保留')],
          next_cursor: null,
          can_create: false,
        }),
      });
      return;
    }
    if (url.pathname.endsWith('/issues/9002')) {
      await firstGate;
      await route.fulfill({ contentType: 'application/json', body: JSON.stringify(detail(9002, '先点击但返回较慢')) });
      return;
    }
    if (url.pathname.endsWith('/issues/9001')) {
      await route.fulfill({ contentType: 'application/json', body: JSON.stringify(detail(9001, '后点击且应保留')) });
      return;
    }
    await route.continue();
  });

  await loginThroughOry(page, accounts.bob, '/plugins');
  await page.getByRole('link', { name: '天气提醒助手' }).click();
  await page.getByRole('tab', { name: 'Issue' }).click();
  await page.getByRole('button', { name: /先点击但返回较慢/ }).click();
  await page.getByRole('button', { name: /后点击且应保留/ }).click();
  await expect(page.getByRole('heading', { name: '后点击且应保留' })).toBeVisible();
  releaseFirst?.();
  await page.waitForTimeout(100);
  await expect(page.getByRole('heading', { name: '后点击且应保留' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '先点击但返回较慢' })).toHaveCount(0);

  await page.getByRole('button', { name: '返回 Issue 列表' }).click();
  await page.getByRole('button', { name: /先点击但返回较慢/ }).click();
  await page.getByLabel('回复内容').fill('不应写入另一条 Issue 的迟到回复');
  await page.getByRole('button', { name: '发送回复' }).click();
  await expect.poll(() => replyStarted).toBe(true);
  await page.getByRole('button', { name: '返回 Issue 列表' }).click();
  await page.getByRole('button', { name: /后点击且应保留/ }).click();
  releaseReply?.();
  await expect(page.getByRole('heading', { name: '后点击且应保留' })).toBeVisible();
  await expect(page.getByText('不应写入另一条 Issue 的迟到回复')).toHaveCount(0);
  await expect(page.getByLabel('回复内容')).toHaveValue('');
  await page.getByLabel('回复内容').fill('当前 Issue 的新回复');
  await expect(page.getByRole('button', { name: '发送回复' })).toBeEnabled();
});

test('late issue response from the previous plugin cannot replace the current plugin', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  const actor = { id: 1, username: 'reader', display_name: 'Reader', avatar_url: null };
  const summary = (pluginId: number, title: string) => ({
    id: pluginId * 100,
    plugin_id: pluginId,
    title,
    state: 'open',
    is_hidden: false,
    author: actor,
    message_count: 1,
    last_message_at: '2026-08-15T00:00:00',
    created_at: '2026-08-15T00:00:00',
    updated_at: '2026-08-15T00:00:00',
    capabilities: {
      can_reply: false,
      can_close: false,
      can_reopen: false,
      can_moderate: false,
      can_hide: false,
      can_unhide: false,
    },
  });
  let firstPluginId: number | undefined;
  let releaseFirst: (() => void) | undefined;
  const firstGate = new Promise<void>((resolve) => { releaseFirst = resolve; });
  await page.route(/\/api\/v1\/plugins\/[^/]+\/issues(?:\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const match = new URL(route.request().url()).pathname.match(/\/plugins\/(\d+)\/issues$/);
    if (!match) return route.continue();
    const pluginId = Number(match[1]);
    if (firstPluginId === undefined) {
      firstPluginId = pluginId;
      await firstGate;
      await route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({
          items: [summary(pluginId, '上一个插件迟到的 Issue')],
          next_cursor: null,
          can_create: false,
        }),
      });
      return;
    }
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({
        items: [summary(pluginId, '当前插件的 Issue')],
        next_cursor: null,
        can_create: false,
      }),
    });
  });

  await page.goto('/#/plugins');
  await page.getByRole('link', { name: '天气提醒助手' }).click();
  await page.getByRole('tab', { name: 'Issue' }).click();
  await expect.poll(() => firstPluginId).toBeDefined();
  await page.goto('/#/plugins');
  await page.getByRole('link', { name: '游戏资料查询' }).click();
  await page.getByRole('tab', { name: 'Issue' }).click();
  releaseFirst?.();
  await expect(page.getByText('当前插件的 Issue')).toBeVisible();
  await page.waitForTimeout(100);
  await expect(page.getByText('当前插件的 Issue')).toBeVisible();
  await expect(page.getByText('上一个插件迟到的 Issue')).toHaveCount(0);
});

test('alice logs in through Ory and sees the market account projection', async ({ page }) => {
  await loginThroughOry(page, accounts.alice);

  await expect(page.getByRole('heading', { name: '我的插件申请' })).toBeVisible();
  await expect.poll(
    () => page.evaluate(() => {
      const user = JSON.parse(localStorage.getItem('currentUser') ?? '{}') as { username?: string; email?: string };
      return `${user.username ?? ''}|${user.email ?? ''}`;
    }),
    { message: 'Ory identity should be projected into the Market user cache' },
  ).toBe('alice|alice@neko-demo.com');
});

test('two Market tabs submit one rotating refresh token exchange', async ({ page }) => {
  await loginThroughOry(page, accounts.alice);
  const secondPage = await page.context().newPage();
  const secondPageSessionSync = secondPage.waitForResponse((response) =>
    response.request().method() === 'GET'
    && response.url() === 'http://localhost:8000/api/v1/auth/me',
  );
  await secondPage.goto('/#/my/plugins');
  expect((await secondPageSessionSync).status()).toBe(200);
  await expect.poll(
    () => secondPage.evaluate(() => {
      const user = JSON.parse(localStorage.getItem('currentUser') ?? '{}') as {
        username?: string;
        email?: string;
      };
      return `${user.username ?? ''}|${user.email ?? ''}`;
    }),
    { message: 'Both tabs should observe Alice before refresh starts' },
  ).toBe(`alice|${accounts.alice.email}`);
  await Promise.all([
    page.waitForLoadState('networkidle'),
    secondPage.waitForLoadState('networkidle'),
  ]);

  let refreshRequests = 0;
  const refreshAttempts: Array<{ page: 'first' | 'second' | 'other'; tokenSuffix: string }> = [];
  let sessionSyncRequests = 0;
  page.context().on('request', (request) => {
    const form = new URLSearchParams(request.postData() ?? '');
    if (
      request.url() === 'http://127.0.0.1:4444/oauth2/token'
      && form.get('grant_type') === 'refresh_token'
    ) {
      refreshRequests += 1;
      const requestPage = request.frame().page();
      refreshAttempts.push({
        page: requestPage === page ? 'first' : requestPage === secondPage ? 'second' : 'other',
        tokenSuffix: (form.get('refresh_token') ?? '').slice(-12),
      });
    }
    if (request.url() === 'http://localhost:8000/api/v1/auth/me') {
      sessionSyncRequests += 1;
    }
  });

  const refreshInPage = (target: Page) => target.evaluate(async () => {
    const auth = await import('/src/services/oauth.ts');
    return auth.refreshOryAccessToken();
  });
  const [firstAccessToken, secondAccessToken] = await Promise.all([
    refreshInPage(page),
    refreshInPage(secondPage),
  ]);

  expect(refreshRequests, JSON.stringify(refreshAttempts)).toBe(1);
  expect(firstAccessToken).toBeTruthy();
  expect(secondAccessToken).toBe(firstAccessToken);
  await expect.poll(() => secondPage.evaluate(() => localStorage.getItem('token'))).toBe(firstAccessToken);
  await expect.poll(() => sessionSyncRequests).toBe(1);
  await secondPage.close();
});

test('auth owner grants Market access and Market enforces it on the next request', async ({ browser, page }) => {
  await loginThroughOry(page, accounts.root);
  await page.goto('http://127.0.0.1:4455/admin/access?app=market&q=reviewer%40neko-demo.com');

  await expect(page.getByRole('heading', { name: '成员授权' })).toBeVisible();
  const reviewer = page.locator('.admin-access-member-candidates button').filter({
    hasText: accounts.reviewer.email,
  });
  await expect(reviewer).toHaveCount(1);
  await reviewer.click();
  await expect(page.locator('.admin-access-member-result')).toBeVisible();

  const roleSelect = page.getByLabel('选择角色');
  const removeRole = page.getByRole('button', { name: '移除角色' });
  const assignedRoles = page.locator('.admin-access-member-result .admin-chip');
  for (const roleCode of await assignedRoles.allTextContents()) {
    await roleSelect.selectOption(roleCode);
    await removeRole.click();
    await expect(assignedRoles.filter({ hasText: roleCode })).toHaveCount(0);
  }

  const reviewerPage = await browser.newPage();
  await loginThroughOry(reviewerPage, accounts.reviewer);
  await reviewerPage.goto('/#/admin');
  await expect(reviewerPage).toHaveURL(/#\/$/);
  await expect(reviewerPage.getByRole('heading', { name: '仪表盘' })).toHaveCount(0);

  await roleSelect.selectOption('plugin_admin');
  await page.getByRole('button', { name: '授予角色' }).click();
  await expect(assignedRoles.filter({ hasText: 'plugin_admin' })).toHaveCount(1);

  await reviewerPage.goto('/#/admin');
  await expect(reviewerPage).toHaveURL(/#\/admin$/);
  await expect(reviewerPage.getByRole('heading', { name: '仪表盘' })).toBeVisible();
  await reviewerPage.close();
});

test('reviewer can enter the admin dashboard through Ory', async ({ browser }) => {
  const page = await loginAdminThroughOry(browser, accounts.reviewer);
  await page.close();
});

test('auth web account center reuses the session and preserves the return target through its API', async ({ page }) => {
  await loginThroughOry(page, accounts.alice);
  const marketReturnTo = 'http://127.0.0.1:5173/#/my/plugins';

  await page.goto(`http://127.0.0.1:4455/account?back_to=${encodeURIComponent(marketReturnTo)}`);

  await expect(page.getByRole('heading', { name: '概览' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '@alice', level: 2 })).toBeVisible();
  await expect(
    page.getByRole('main').locator('p').filter({ hasText: /^alice@neko-demo\.com$/ }),
  ).toBeVisible();
  await expect.poll(
    () => page.evaluate(async (returnTo) => {
      const response = await fetch(`/api/account/session?back_to=${encodeURIComponent(returnTo)}`);
      const payload = await response.json() as {
        account?: {
          email?: { verified?: boolean };
          market?: { returnTo?: string };
        };
      };
      return `${payload.account?.email?.verified ?? false}|${payload.account?.market?.returnTo ?? ''}`;
    }, marketReturnTo),
    { message: 'Auth web should expose the verified session and trusted Market return target' },
  ).toBe(`true|${marketReturnTo}`);
});

test('unverified Ory email cannot submit a plugin review request', async ({ page }) => {
  const suffix = `pending_${Date.now().toString(36)}`;
  const pluginName = `Pending E2E Plugin ${suffix}`;

  await loginThroughOry(page, accounts.pending, '/upload');
  await fillUploadForm(page, pluginName);
  await page.getByRole('button', { name: '提交审核申请' }).click();

  await expect(page.getByText('请先验证邮箱', { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/#\/upload$/);
});

test('upload creates a review submission visible in admin workspace', async ({ browser, page }) => {
  test.setTimeout(90_000);
  const suffix = Date.now().toString(36);
  const pluginName = `E2E Plugin ${suffix}`;

  await loginThroughOry(page, accounts.alice, '/upload');
  await page.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await page.reload();
  await fillUploadForm(page, pluginName);
  await page.getByRole('button', { name: '提交审核申请' }).click();

  await expect(page).toHaveURL(/\/my\/plugins\?submission=\d+/);
  const submittedDialog = page.getByRole('dialog', { name: pluginName });
  await expect(submittedDialog).toBeVisible();
  await submittedDialog.getByRole('button', { name: 'Close' }).click();
  await expect(submittedDialog).toBeHidden();
  await expect(page.getByRole('heading', { name: '我的插件申请' })).toBeVisible();
  await expect(page.getByRole('heading', { name: pluginName })).toBeVisible();
  await expect(page.getByText('刚刚提交')).toBeVisible();
  const submittedCard = page.locator('article').filter({ hasText: pluginName });
  await expect(submittedCard).toHaveCount(1);
  await submittedCard.getByRole('button', { name: '查看详情' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByRole('dialog').getByRole('button', { name: /审核意见/ })).toBeVisible();
  await expect(page.getByRole('dialog').getByText(repositoryFixtureUrl)).toBeVisible();
  await page.getByRole('dialog').getByRole('button', { name: '版本更新' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '提交新 Revision' }).click();
  await page.getByLabel('修复说明').fill('补充 Ory e2e 测试里的更新快照。');
  await page.getByText('同时更新简介或开源协议').click();
  await page.getByLabel('插件简介').fill('Updated end to end submission for the Ory review workspace.');
  await page.getByRole('dialog').getByRole('button', { name: '确认提交新 Revision' }).click();
  await expect(page.getByRole('dialog').getByText('Revision 2').first()).toBeVisible();
  await page.getByRole('dialog').getByRole('button', { name: '审核沟通' }).click();
  await page.getByRole('dialog').getByLabel('留言内容').fill('Revision 2 已补充说明，请审核。');
  await page.getByRole('dialog').getByRole('button', { name: '发送留言' }).click();
  await expect(page.getByRole('dialog').getByText('Revision 2 已补充说明，请审核。')).toBeVisible();

  const adminPage = await loginAdminThroughOry(browser, accounts.reviewer);
  await adminPage.evaluate(() => localStorage.setItem('neko.market.locale', 'zh-CN'));
  await adminPage.goto('/#/admin/review/workspace');

  await expect(adminPage.getByRole('heading', { name: /审核工作区|Review workspace/i })).toBeVisible();
  const selectedSubmission = adminPage.locator('section').filter({
    has: adminPage.getByRole('heading', { name: pluginName, level: 3 }),
  });
  await expect(selectedSubmission.getByRole('heading', { name: pluginName, level: 3 })).toBeVisible();
  await expect(selectedSubmission.getByText(/^(已提交|Submitted)$/)).toBeVisible();
  await expect(selectedSubmission.getByText('Revision 2 已补充说明，请审核。')).toBeVisible();
  await selectedSubmission.getByLabel(/留言内容|Message/i).fill('收到，正在检查新的提交。');
  await selectedSubmission.getByRole('button', { name: /发送留言|Send message/i }).click();
  await expect(selectedSubmission.getByText('收到，正在检查新的提交。')).toBeVisible();

  await page.getByRole('dialog').getByRole('button', { name: '概览' }).click();
  await page.getByRole('dialog').getByRole('button', { name: '审核沟通' }).click();
  await expect(page.getByRole('dialog').getByText('收到，正在检查新的提交。')).toBeVisible();
  await adminPage.close();
});
