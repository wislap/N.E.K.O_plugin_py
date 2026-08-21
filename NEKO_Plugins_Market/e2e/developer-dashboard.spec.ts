import { expect, test, type Page } from "@playwright/test";

const user = {
  id: 7,
  username: "plugin-author",
  email: "author@example.com",
  display_name: "插件作者",
  avatar_url: null,
  bio: null,
  is_active: true,
  created_at: "2026-08-01T00:00:00",
  updated_at: "2026-08-20T00:00:00",
  last_login: null,
  email_verified: true,
  permissions: [],
  account_summary: null,
};

const draft = {
  id: 44,
  author_id: 7,
  plugin_id: null,
  status: "draft",
  decision: null,
  current_snapshot_id: 51,
  current_review_case_id: null,
  created_at: "2026-08-20T00:00:00",
  updated_at: "2026-08-20T00:00:00",
  submitted_at: null,
  closed_at: null,
  current_snapshot: {
    id: 51,
    submission_id: 44,
    revision_number: 1,
    repo_url: "https://github.com/example/draft-plugin",
    plugin_name: "草稿插件",
    plugin_slug: "draft-plugin",
    description: "尚未提交的插件",
    short_description: "尚未提交的插件",
    tags: [],
    metadata: {},
    created_at: "2026-08-20T00:00:00",
  },
  review_counts: { critical: 0, major: 0, minor: 0, nitpick: 0, unresolved: 0 },
  review_progress: null,
};

const activeSubmission = {
  ...draft,
  id: 46,
  status: "in_review",
  current_snapshot: {
    ...draft.current_snapshot,
    id: 53,
    submission_id: 46,
    plugin_name: "审核中插件",
    plugin_slug: "reviewing-plugin",
  },
  review_progress: {
    phase: "checking",
    next_actor: "system",
    title: "平台正在读取发布证据",
    description: "无需开发者操作",
    automated_check: null,
  },
};

const dashboard = {
  user: {
    id: user.id,
    username: user.username,
    display_name: user.display_name,
    avatar_url: user.avatar_url,
  },
  metrics: {
    published_plugins: 1,
    total_downloads: 1284,
    total_likes: 43,
  },
  action_total: 7,
  action_total_capped: false,
  actions: [draft],
  plugins: [
    {
      id: 31,
      name: "联网搜索",
      slug: "web-search",
      icon_url: null,
      repo_url: "https://github.com/example/web-search",
      status: "approved",
      download_count: 1284,
      likes: 43,
      stable_version: {
        version: "1.6.0",
        channel: "stable",
        package_url: "https://example.com/stable.neko",
        package_sha256: "a".repeat(64),
        payload_hash: null,
        verification_status: "passed",
        verification_summary: "标准发布证据已验证",
        created_at: "2026-08-20T00:00:00",
      },
      beta_version: {
        version: "1.7.0-beta.1",
        channel: "beta",
        package_url: "https://example.com/beta.neko",
        package_sha256: "b".repeat(64),
        payload_hash: null,
        verification_status: "unverified",
        verification_summary: "未自动验证",
        created_at: "2026-08-20T00:00:00",
      },
    },
    {
      id: 32,
      name: "已下架插件",
      slug: "disabled-plugin",
      icon_url: null,
      repo_url: "https://github.com/example/disabled-plugin",
      status: "disabled",
      download_count: 8,
      likes: 1,
      stable_version: null,
      beta_version: null,
    },
  ],
  active_submissions: [activeSubmission],
};

async function mockDeveloperApis(page: Page, dashboardBody = dashboard) {
  const unknownPaths: string[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown;
    if (path === "/api/v1/auth/me") {
      body = user;
    } else if (path === "/api/v1/me/developer-dashboard") {
      body = dashboardBody;
    } else if (path === "/api/v1/me/developer-dashboard/plugins") {
      body = dashboard.plugins;
    } else if (path === "/api/v1/review/submissions/mine") {
      body = {
        items: [draft, activeSubmission],
        total: 2,
        page: 1,
        page_size: 100,
        total_pages: 1,
        has_next: false,
        has_prev: false,
      };
    } else if (path === "/api/v1/notifications/unread-count") {
      body = { count: 0 };
    } else if (path === "/api/v1/admin/permissions/users/me") {
      body = { permissions: [] };
    } else if (path === "/api/v1/plugins/stats") {
      body = {
        total_plugins: 1,
        total_downloads: 1284,
        active_developers: 1,
        new_plugins_this_week: 1,
      };
    } else if (path === "/api/v1/zones") {
      body = [];
    } else if (/\/api\/v1\/plugins\/(featured|popular|newest)$/.test(path)) {
      body = [];
    } else {
      unknownPaths.push(path);
      await route.fulfill({
        status: 404,
        contentType: "application/json",
        body: JSON.stringify({ detail: "unexpected mocked API request" }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  return unknownPaths;
}

async function seedSession(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem("oryAuthSessionSource", "ory-hydra-pkce");
    localStorage.setItem("token", "developer-dashboard-e2e-token");
  });
}

test("the avatar menu opens a focused developer management shell", async ({ page }) => {
  const unknownPaths = await mockDeveloperApis(page);
  await seedSession(page);
  await page.goto("/#/");

  await page.getByRole("button", { name: "打开用户菜单" }).click();
  await page.getByRole("menuitem", { name: "开发者工作台" }).click();

  await expect(page).toHaveURL(/#\/developer$/);
  await expect(page.getByRole("heading", { name: "开发者工作台" })).toBeVisible();
  const developerNavigation = page.getByRole("navigation", { name: "开发者中心" });
  await expect(developerNavigation.getByRole("link", { name: "概览" })).toBeVisible();
  await expect(developerNavigation.getByRole("link", { name: "我的插件" })).toBeVisible();
  await expect(developerNavigation.getByRole("link", { name: "审核申请" })).toBeVisible();
  await expect.poll(async () => {
    const box = await page.locator('[data-slot="sidebar-container"]').boundingBox();
    return Math.round(box?.width ?? 0);
  }).toBe(240);
  await expect.poll(() => page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )).toBe(true);
  await expect(page.getByText("需要你处理")).toBeVisible();
  await expect(
    page.locator("article").filter({ hasText: "需要处理" }).getByText("7", { exact: true }),
  ).toBeVisible();
  await expect(
    page.locator("article").filter({ hasText: "累计下载" }).getByText("1,284", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("main").getByRole("heading", { name: "联网搜索" })).toHaveCount(0);
  await expect(page.getByRole("main").getByRole("heading", { name: "审核申请" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "继续填写" })).toHaveAttribute(
    "href",
    "#/developer/submissions?submission=44",
  );
  await expect(page.getByRole("link", { name: "打开投稿列表" })).toHaveAttribute(
    "href",
    "#/developer/submissions",
  );

  await expect(page.locator("footer")).toHaveCount(0);

  const sidebarToggle = page.getByRole("main").getByRole("button", { name: "折叠侧边栏" });
  await sidebarToggle.click();
  await expect(page.locator('[data-slot="sidebar"][data-side="left"]')).toHaveAttribute("data-state", "collapsed");
  await expect.poll(async () => {
    const box = await page.locator('[data-slot="sidebar-container"]').boundingBox();
    return Math.round(box?.width ?? 0);
  }).toBe(56);

  await developerNavigation.getByRole("link", { name: "我的插件" }).click();
  await expect(page).toHaveURL(/#\/developer\/plugins$/);
  await expect(page.getByRole("main").getByRole("heading", { name: "我的插件" })).toBeVisible();
  await expect(page.getByRole("main").getByRole("heading", { name: "联网搜索" })).toBeVisible();
  await expect(page.getByText("stable · 1.6.0 · GitHub Actions 已验证")).toBeVisible();
  await expect(page.getByText("beta · 1.7.0-beta.1 · 未自动验证")).toBeVisible();
  const disabledPlugin = page.locator("article").filter({
    has: page.getByRole("heading", { name: "已下架插件" }),
  });
  await expect(disabledPlugin.getByRole("link", { name: "打开插件页" })).toHaveCount(0);
  await expect(disabledPlugin.getByRole("link", { name: /发布.*版本/ })).toHaveCount(0);

  await developerNavigation.getByRole("link", { name: "审核申请" }).click();
  await expect(page).toHaveURL(/#\/developer\/submissions$/);
  await expect(page.getByRole("main").getByRole("heading", { name: "审核申请" })).toBeVisible();
  await expect(page.getByRole("main").getByRole("heading", { name: "草稿插件" })).toBeVisible();
  expect(unknownPaths).toEqual([]);
});

test("the developer dashboard remains usable from the signed-in mobile menu", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const unknownPaths = await mockDeveloperApis(page, {
    ...dashboard,
    action_total: 0,
    action_total_capped: true,
    actions: [],
  });
  await seedSession(page);
  await page.goto("/#/developer");

  await expect(page.getByRole("heading", { name: "开发者工作台" })).toBeVisible();
  await expect(page.getByText("待确认", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("还有较早的审核申请")).toBeVisible();
  await expect(page.getByRole("link", { name: "打开投稿列表" })).toBeVisible();
  await expect.poll(() => page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )).toBe(true);

  await page.getByRole("button", { name: "打开侧边栏" }).click();
  const mobileNavigation = page.getByRole("navigation", { name: "开发者中心" });
  await expect(mobileNavigation.getByRole("link", { name: "概览" })).toBeVisible();
  await mobileNavigation.getByRole("link", { name: "我的插件" }).click();
  await expect(page).toHaveURL(/#\/developer\/plugins$/);
  await expect(mobileNavigation).toBeHidden();
  await expect(page.getByRole("main").getByRole("heading", { name: "我的插件" })).toBeVisible();
  expect(unknownPaths).toEqual([]);
});

test("the submission list can reach records beyond its first page", async ({ page }) => {
  const unknownPaths = await mockDeveloperApis(page);
  let secondPageAttempts = 0;
  await page.route("**/api/v1/review/submissions/mine**", async (route) => {
    const requestedPage = Number(new URL(route.request().url()).searchParams.get("page") ?? "1");
    const olderDraft = {
      ...draft,
      id: 144,
      current_snapshot: {
        ...draft.current_snapshot,
        id: 151,
        submission_id: 144,
        plugin_name: "较早待办",
      },
    };
    if (requestedPage === 2 && secondPageAttempts++ === 0) {
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ detail: "temporary page failure" }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: requestedPage === 1 ? [draft] : [olderDraft],
        total: 2,
        page: requestedPage,
        page_size: 100,
        total_pages: 2,
        has_next: requestedPage === 1,
        has_prev: requestedPage > 1,
      }),
    });
  });
  await seedSession(page);
  await page.goto("/#/my/plugins");

  await expect(page.getByRole("heading", { name: "草稿插件" })).toBeVisible();
  await page.getByRole("button", { name: "加载更多投稿" }).click();
  await expect(page.getByText("更多投稿加载失败，已加载的内容不受影响。")).toBeVisible();
  await expect(page.getByRole("heading", { name: "草稿插件" })).toBeVisible();
  await page.getByRole("button", { name: "重试加载更多" }).click();
  await expect(page.getByRole("heading", { name: "较早待办" })).toBeVisible();
  await expect(page.getByRole("button", { name: "加载更多投稿" })).toHaveCount(0);
  expect(unknownPaths).toEqual([]);
});

test("a deep link opens an owned submission beyond the first list page directly", async ({ page }) => {
  const unknownPaths = await mockDeveloperApis(page);
  const olderDraft = {
    ...draft,
    id: 144,
    current_snapshot: {
      ...draft.current_snapshot,
      id: 151,
      submission_id: 144,
      plugin_name: "较早待办",
    },
  };
  await page.route("**/api/v1/review/submissions/mine**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [draft],
        total: 101,
        page: 1,
        page_size: 100,
        total_pages: 2,
        has_next: true,
        has_prev: false,
      }),
    });
  });
  await page.route(/\/api\/v1\/review\/submissions\/144(?:\/workspace)?$/, async (route) => {
    const isWorkspace = new URL(route.request().url()).pathname.endsWith("/workspace");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(isWorkspace ? {
        submission: olderDraft,
        overview: {
          action_required: true,
          action_count: 1,
          automatic_action_count: 0,
          current_feedback_action_count: 0,
          automatic_attention_count: 0,
          unresolved_feedback_count: 0,
          current_revision: 1,
          next_actor: "author",
          last_meaningful_at: "2026-08-20T00:00:00",
        },
        automated_review: { matrix: null, evidence: null, finding_diff: null },
        feedback: [],
        revisions: [{
          snapshot: olderDraft.current_snapshot,
          review_status: null,
          decision: null,
          unresolved_feedback_count: 0,
        }],
        activity: {
          raw_count: 0,
          total_raw_count: 0,
          has_more: false,
          next_cursor: null,
          groups: [],
        },
      } : {
        ...olderDraft,
        snapshots: [olderDraft.current_snapshot],
        review_cases: [],
        events: [],
      }),
    });
  });
  await seedSession(page);
  await page.goto("/#/my/plugins?submission=144");

  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("较早待办", { exact: true }).first()).toBeVisible();
  expect(unknownPaths).toEqual([]);
});
