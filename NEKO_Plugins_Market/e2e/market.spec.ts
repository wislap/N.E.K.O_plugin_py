import { expect, type Browser, type Page, test } from '@playwright/test';

type DemoAccount = {
  email: string;
  password: string;
};

const accounts = {
  alice: {
    email: 'alice@neko-demo.com',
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
} satisfies Record<string, DemoAccount>;

async function submitOryLogin(page: Page, account: DemoAccount) {
  await expect(page).toHaveURL(/127\.0\.0\.1:4455/);
  await page.locator('input[name="identifier"], input[name="traits.email"], input[type="email"]').first().fill(account.email);
  await page.locator('input[name="password"], input[type="password"]').first().fill(account.password);
  await page.locator('form').first().locator('button[type="submit"]').click();
}

async function loginThroughOry(page: Page, account: DemoAccount, next = '/my/plugins') {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', { name: '继续登录' }).click();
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
  await page.getByRole('button', { name: '继续登录' }).click();
  await submitOryLogin(page, account);
  await expect(page).toHaveURL(/#\/admin$/);
  await expect(page.getByRole('heading', { name: '仪表盘' })).toBeVisible();
  return page;
}

async function fillUploadForm(page: Page, suffix: string, pluginName: string) {
  await page.getByLabel('仓库 URL').fill(`https://github.com/wislap/n.e.k.o_plugin_e2e_${suffix}`);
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

test('reviewer can enter the admin dashboard through Ory', async ({ browser }) => {
  const page = await loginAdminThroughOry(browser, accounts.reviewer);
  await page.close();
});

test('auth web account center reuses the Ory session and preserves market return target', async ({ page }) => {
  await loginThroughOry(page, accounts.alice);

  await page.goto('http://127.0.0.1:4455/account?return_to=http%3A%2F%2F127.0.0.1%3A5173%2F%23%2Fmy%2Fplugins');

  await expect(page.getByRole('heading', { name: '概览' })).toBeVisible();
  await expect(page.getByText('Alice Demo').first()).toBeVisible();
  await expect(page.getByText('alice@neko-demo.com').first()).toBeVisible();
  await expect.poll(
    () => page.evaluate(async () => {
      const response = await fetch('/api/account/session');
      const payload = await response.json() as { account?: { email?: { verified?: boolean } } };
      return payload.account?.email?.verified;
    }),
    { message: 'Auth web should expose the verified Kratos email state' },
  ).toBe(true);
  const backToMarket = page.getByRole('link', { name: '返回 Market' });
  await expect(backToMarket).toBeVisible();
  await expect(backToMarket).toHaveAttribute('href', 'http://127.0.0.1:5173/#/my/plugins');
});

test('unverified Ory email cannot submit a plugin review request', async ({ page }) => {
  const suffix = `pending_${Date.now().toString(36)}`;
  const pluginName = `Pending E2E Plugin ${suffix}`;

  await loginThroughOry(page, accounts.pending, '/upload');
  await fillUploadForm(page, suffix, pluginName);
  await page.getByRole('button', { name: '提交审核申请' }).click();

  await expect(page.getByText('请先验证邮箱', { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/#\/upload$/);
});

test('upload creates a review submission visible in admin workspace', async ({ browser, page }) => {
  const suffix = Date.now().toString(36);
  const pluginName = `E2E Plugin ${suffix}`;

  await loginThroughOry(page, accounts.alice, '/upload');
  await fillUploadForm(page, suffix, pluginName);
  await page.getByRole('button', { name: '提交审核申请' }).click();

  await expect(page).toHaveURL(/\/my\/plugins\?submission=\d+/);
  await expect(page.getByRole('heading', { name: '我的插件申请' })).toBeVisible();
  await expect(page.getByRole('heading', { name: pluginName })).toBeVisible();
  await expect(page.getByText('刚刚提交')).toBeVisible();
  await page.getByRole('button', { name: '查看详情' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByRole('dialog').getByRole('heading', { name: '审核意见' })).toBeVisible();
  await expect(page.getByRole('dialog').getByText(`https://github.com/wislap/n.e.k.o_plugin_e2e_${suffix}`)).toBeVisible();
  await page.getByRole('dialog').getByRole('button', { name: '提交更新' }).click();
  await page.getByLabel('分支或标签').fill('fix-e2e');
  await page.getByLabel('更新说明').fill('补充 Ory e2e 测试里的更新快照。');
  await page.getByRole('dialog').getByRole('button', { name: '提交更新快照' }).click();
  await expect(page.getByRole('dialog').getByText('fix-e2e').first()).toBeVisible();

  const adminPage = await loginAdminThroughOry(browser, accounts.reviewer);
  await adminPage.goto('/#/admin/review/workspace');

  await expect(adminPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
  await expect(adminPage.getByRole('heading', { name: pluginName })).toBeVisible();
  await expect(adminPage.getByText('待审核').first()).toBeVisible();
  await adminPage.close();
});
