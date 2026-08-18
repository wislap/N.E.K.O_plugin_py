import { expect, test, type Page } from '@playwright/test';

const currentUser = {
  id: 1,
  username: 'theme-reviewer',
  display_name: 'Theme Reviewer',
  email: 'theme-reviewer@example.com',
  is_active: true,
  created_at: '2026-08-11T00:00:00Z',
  updated_at: '2026-08-11T00:00:00Z',
  email_verified: true,
  permissions: [],
};

async function mockThemeApis(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = {};

    if (path === '/api/v1/auth/me') {
      body = currentUser;
    } else if (path === '/api/v1/admin/permissions/users/me') {
      body = {
        user_id: currentUser.id,
        username: currentUser.username,
        permissions: ['plugin:zone'],
      };
    } else if (path === '/api/v1/admin/zones') {
      body = [{
        id: 1,
        name: '游戏区',
        slug: 'game',
        description: '游戏插件',
        color: '#3b82f6',
        sort_order: 1,
        created_at: '2026-08-11T00:00:00Z',
        updated_at: '2026-08-11T00:00:00Z',
      }];
    } else if (path === '/api/v1/zones') {
      body = [];
    } else if (path === '/api/v1/plugins') {
      body = { items: [], total: 0, page: 1, page_size: 100, total_pages: 0 };
    } else if (/\/api\/v1\/plugins\/(featured|popular|newest)$/.test(path)) {
      body = [];
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  });
}

function relativeLuminance([red, green, blue]: number[]) {
  const channels = [red, green, blue].map((channel) => {
    const value = channel / 255;
    return value <= 0.04045
      ? value / 12.92
      : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function contrastRatio(foreground: number[], background: number[]) {
  const lighter = Math.max(relativeLuminance(foreground), relativeLuminance(background));
  const darker = Math.min(relativeLuminance(foreground), relativeLuminance(background));
  return (lighter + 0.05) / (darker + 0.05);
}

function rgbChannels(color: string) {
  const channels = color.match(/\d+(?:\.\d+)?/g)?.slice(0, 3).map(Number);
  if (!channels || channels.length !== 3) {
    throw new Error(`Expected an RGB color, received ${color}`);
  }
  return channels;
}

test('light theme keeps destructive actions readable', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('theme', 'light');
    localStorage.setItem('token', 'theme-token');
    localStorage.setItem('oryAuthSessionSource', 'ory-hydra-pkce');
  });
  await mockThemeApis(page);

  await page.goto('/#/admin/zones');
  const zoneRow = page.getByRole('row').filter({ hasText: '游戏区' });
  await zoneRow.getByRole('button').nth(1).click();

  const deleteButton = page.getByRole('button', { name: '删除', exact: true }).last();
  await expect(deleteButton).toBeVisible();
  const colors = await deleteButton.evaluate((element) => {
    const style = getComputedStyle(element);
    return { foreground: style.color, background: style.backgroundColor };
  });

  expect(
    contrastRatio(rgbChannels(colors.foreground), rgbChannels(colors.background)),
  ).toBeGreaterThanOrEqual(4.5);
});

test('hero particle color follows an in-page theme change', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('theme', 'light');
    const contextPrototype = CanvasRenderingContext2D.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(contextPrototype, 'fillStyle');
    const observedColors: string[] = [];
    Object.defineProperty(window, '__heroParticleColors', { value: observedColors });
    if (descriptor?.get && descriptor.set) {
      Object.defineProperty(contextPrototype, 'fillStyle', {
        configurable: true,
        get: descriptor.get,
        set(value) {
          observedColors.push(String(value));
          descriptor.set?.call(this, value);
        },
      });
    }
  });
  await mockThemeApis(page);

  await page.goto('/#/');
  await expect.poll(() => page.evaluate(() => (
    new Set((window as Window & { __heroParticleColors: string[] }).__heroParticleColors).size
  ))).toBe(1);

  await page.getByRole('button', { name: '切换到黑夜模式' }).click();
  await expect.poll(() => page.evaluate(() => (
    new Set((window as Window & { __heroParticleColors: string[] }).__heroParticleColors).size
  ))).toBeGreaterThan(1);
});

test('dark theme preserves the existing markdown code surface', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('theme', 'dark'));
  await mockThemeApis(page);
  await page.goto('/#/login');
  await expect(page.locator('html')).toHaveClass(/dark/);

  const styles = await page.evaluate(() => {
    const prose = document.createElement('div');
    prose.className = 'prose prose-invert';
    const pre = document.createElement('pre');
    pre.textContent = 'code';
    prose.appendChild(pre);
    document.body.append(prose);
    const preStyle = getComputedStyle(pre);
    return {
      codeBackground: preStyle.backgroundColor,
      codeBorder: preStyle.borderTopColor,
    };
  });

  expect(styles).toEqual({
    codeBackground: 'rgb(10, 10, 18)',
    codeBorder: 'rgb(30, 41, 59)',
  });
});

test('repository README code and tables remain readable in both themes', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('theme', 'light'));
  await mockThemeApis(page);
  await page.goto('/#/login');

  const styles = await page.evaluate(() => {
    const prose = document.createElement('div');
    prose.className = 'plugin-readme prose max-w-none dark:prose-invert';
    const pre = document.createElement('pre');
    const code = document.createElement('code');
    code.className = 'hljs';
    const keyword = document.createElement('span');
    keyword.className = 'hljs-keyword';
    keyword.textContent = 'const';
    code.append(keyword);
    pre.append(code);

    const tableWrapper = document.createElement('div');
    tableWrapper.className = 'not-prose';
    const table = document.createElement('table');
    const row = document.createElement('tr');
    const header = document.createElement('th');
    header.textContent = 'Name';
    row.append(header);
    table.append(row);
    tableWrapper.append(table);
    prose.append(pre, tableWrapper);
    document.body.append(prose);

    const read = () => ({
      code: getComputedStyle(keyword).color,
      codeBackground: getComputedStyle(pre).backgroundColor,
      table: getComputedStyle(header).color,
      tableBackground: getComputedStyle(header).backgroundColor,
    });
    const light = read();
    document.documentElement.classList.remove('light');
    document.documentElement.classList.add('dark');
    const dark = read();
    return { light, dark };
  });

  expect(contrastRatio(rgbChannels(styles.light.code), rgbChannels(styles.light.codeBackground)))
    .toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio(rgbChannels(styles.light.table), rgbChannels(styles.light.tableBackground)))
    .toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio(rgbChannels(styles.dark.code), rgbChannels(styles.dark.codeBackground)))
    .toBeGreaterThanOrEqual(4.5);
  expect(contrastRatio(rgbChannels(styles.dark.table), rgbChannels(styles.dark.tableBackground)))
    .toBeGreaterThanOrEqual(4.5);
});
