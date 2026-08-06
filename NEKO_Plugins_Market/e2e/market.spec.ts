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
    await page.getByRole('button', { name: '确认授权' }).click();
  }
}

async function loginThroughOry(page: Page, account: DemoAccount, next = '/my/plugins') {
  await page.goto(`/#/login?next=${encodeURIComponent(next)}`);
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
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
  await page.getByRole('button', { name: /继续(?:登录|授权)/ }).click();
  await submitOryLogin(page, account);
  await expect(page).toHaveURL(/#\/admin$/);
  await expect(page.getByRole('heading', { name: '仪表盘' })).toBeVisible();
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
  const suffix = Date.now().toString(36);
  const pluginName = `E2E Plugin ${suffix}`;

  await loginThroughOry(page, accounts.alice, '/upload');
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

  const adminPage = await loginAdminThroughOry(browser, accounts.reviewer);
  await adminPage.goto('/#/admin/review/workspace');

  await expect(adminPage.getByRole('heading', { name: '审核工作区' })).toBeVisible();
  const selectedSubmission = adminPage.locator('section').filter({
    has: adminPage.getByRole('heading', { name: pluginName, level: 3 }),
  });
  await expect(selectedSubmission.getByRole('heading', { name: pluginName, level: 3 })).toBeVisible();
  await expect(selectedSubmission.getByText('已提交', { exact: true })).toBeVisible();
  await adminPage.close();
});
