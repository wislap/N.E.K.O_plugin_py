import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  expect,
  type BrowserContext,
  type Page,
  type Request,
  type Response,
  test,
} from "@playwright/test";

import {
  apiJson,
  ensurePluginAdminReviewer,
  type LoginCredentials,
  loginThroughOry,
  marketToken,
  runOneReviewJob,
} from "./market-auth-helpers";

type Submission = {
  id: number;
  author_id: number;
  status: "draft" | "submitted" | "in_review" | "closed";
  decision: "approved" | "rejected" | "canceled" | "superseded" | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
};

type ReviewApprovalGate = {
  status: "waiting" | "ready" | "blocked" | "attention";
  can_approve: boolean;
  blockers: Array<{ code: string; message: string }>;
};

type PluginVersion = {
  id: number;
  plugin_id: number;
  version: string;
  channel: string;
  is_latest: boolean;
  yanked_at: string | null;
  yanked_reason: string | null;
  changelog: string | null;
  package_url: string;
  package_sha256: string;
  payload_hash: string | null;
  release_tag: string;
  release_url: string;
  source_commit: string | null;
  source_repo_url: string;
  verification_status: string;
};

type ReleaseCandidate = {
  tag_name: string;
  release_url: string;
  has_package_asset: boolean;
  publication_state: "available" | "published" | "yanked";
  existing_version_id: number | null;
  yanked_reason: string | null;
};

type YankResponse = {
  yanked: PluginVersion;
  promoted: PluginVersion | null;
};

type PublicPlugin = {
  id: number;
  name: string;
  slug: string;
  latest_version: {
    version: string;
    channel: string;
    package_url: string;
    package_sha256: string;
  } | null;
};

type Notification = {
  id: number;
  type: string;
  content: string | null;
  target_url: string | null;
  dismissed_at: string | null;
};

type YankLedgerEntry = {
  method: string;
  pathname: string;
  body: unknown;
  responseStatuses: number[];
  terminal: "pending" | "finished" | "failed";
  failureText: string | null;
};

type YankRouteResult =
  | { ok: true; transition: YankResponse }
  | { ok: false; status: number; body: string };

type VersionAuditRow = {
  id: number;
  plugin_id: number;
  version: string;
  channel: string;
  is_latest: number;
  yanked_at: string | null;
  yanked_reason: string | null;
  yanked_by: number | null;
  package_url: string;
  package_sha256: string;
  release_url: string;
  source_commit: string | null;
};

type PersistedAudit = {
  versions: VersionAuditRow[];
  plugin: Array<{ id: number; slug: string; repo_url: string; status: string }>;
  submission: Array<{
    id: number;
    status: string;
    decision: string | null;
    plugin_id: number | null;
  }>;
  notifications: Array<{
    id: number;
    type: string;
    content: string | null;
    target_url: string | null;
    dismissed_at: string | null;
  }>;
  latestCount: number;
  integrity: string;
  foreignKeyViolations: unknown[];
};

type CleanupAudit = {
  pluginIds: number[];
  versionPluginIds: number[];
  submissionPluginId: number | null;
  notifications: Array<{
    id: number;
    type: string;
    target_url: string | null;
    dismissed_at: string | null;
  }>;
  integrity: string;
  foreignKeyViolations: unknown[];
};

const accounts = {
  alice: { email: "alice@neko-demo.com", password: "password123" },
  reviewer: { email: "reviewer@neko-demo.com", password: "password123" },
  root: { email: "root@example.com", password: "password" },
} satisfies Record<string, LoginCredentials>;

const API_BASE_URL =
  process.env.E2E_MARKET_API_URL ?? "http://127.0.0.1:8000/api/v1";
const repositoryUrl =
  "https://github.com/StarrySerendipity/n.e.k.o_plugin_codex_adapter";
const repositoryCommit = "70c582b91f4eb03f9cee4c393d3393e97f7b79a6";
const releaseUrl = `${repositoryUrl}/releases/tag/v0.1.0`;
const pluginSlug = "codex_adapter";
const expectedPackageSha256 =
  "4a374de2d6b9ce3e65698fb522e286e91bbd81890f18d6d90f064b267a95f839";
const marketRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "..",
);
const databasePath =
  process.env.E2E_MARKET_DATABASE_PATH ??
  path.join(marketRoot, "plugin_market.db");

async function submitWithBoundedGithubRetry(page: Page, submissionId: number) {
  let lastStatus = 0;
  let lastBody = "";
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    const response = await page
      .context()
      .request.post(
        `${API_BASE_URL}/review/submissions/${submissionId}/submit`,
        {
          headers: { authorization: `Bearer ${await marketToken(page)}` },
          data: { note: "Submit the immutable yank response-loss fixture." },
          timeout: 30_000,
        },
      );
    lastStatus = response.status();
    lastBody = await response.text();
    if (lastStatus === 200) return JSON.parse(lastBody) as Submission;
    if (lastStatus !== 400 || !lastBody.includes("GitHub commit 解析暂时失败"))
      break;
    test.info().annotations.push({
      type: "github-network-retry",
      description: `submit attempt ${attempt} hit a transient GitHub resolution failure`,
    });
    if (attempt < 3)
      await new Promise((resolve) => setTimeout(resolve, attempt * 500));
  }
  expect(lastStatus, `submit response: ${lastBody}`).toBe(200);
  throw new Error("unreachable");
}

function requireValue<T>(value: T | null, label: string): T {
  if (value === null) throw new Error(`${label} is unavailable`);
  return value;
}

function retainNullable<T>(value: T | null): T | null {
  return value;
}

function normalizeError(error: unknown, label: string): Error {
  if (error instanceof Error) return error;
  return new Error(`${label}: ${String(error)}`, { cause: error });
}

async function collectCleanupFailure(
  failures: Error[],
  label: string,
  action: () => Promise<unknown>,
) {
  try {
    await action();
  } catch (error) {
    failures.push(
      new Error(
        `${label}: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      ),
    );
  }
}

function readPersistedAudit(
  pluginId: number,
  submissionId: number,
): PersistedAudit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const versions = database
      .prepare(
        `
      SELECT id, plugin_id, version, channel, is_latest, yanked_at, yanked_reason,
             yanked_by, package_url, package_sha256, release_url, source_commit
      FROM versions
      WHERE plugin_id = ?
      ORDER BY id
    `,
      )
      .all(pluginId) as VersionAuditRow[];
    const plugin = database
      .prepare(
        `
      SELECT id, slug, repo_url, status
      FROM plugins
      WHERE id = ?
    `,
      )
      .all(pluginId) as PersistedAudit["plugin"];
    const submission = database
      .prepare(
        `
      SELECT id, status, decision, plugin_id
      FROM plugin_submissions
      WHERE id = ?
    `,
      )
      .all(submissionId) as PersistedAudit["submission"];
    const notifications = database
      .prepare(
        `
      SELECT id, type, content, target_url, dismissed_at
      FROM notifications
      WHERE type = 'version.yanked' AND target_url = ?
      ORDER BY id
    `,
      )
      .all(
        `/plugin/${pluginId}?tab=versions`,
      ) as PersistedAudit["notifications"];
    const latest = database
      .prepare(
        `
      SELECT COUNT(*) AS count
      FROM versions
      WHERE plugin_id = ? AND channel = 'stable' AND is_latest = 1 AND yanked_at IS NULL
    `,
      )
      .get(pluginId) as { count: number };
    const integrity = database.prepare("PRAGMA integrity_check").get() as {
      integrity_check: string;
    };
    return {
      versions,
      plugin,
      submission,
      notifications,
      latestCount: latest.count,
      integrity: integrity.integrity_check,
      foreignKeyViolations: database.prepare("PRAGMA foreign_key_check").all(),
    };
  } finally {
    database.close();
  }
}

function readPluginIdsForSlug(slug: string): number[] {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    return (
      database
        .prepare("SELECT id FROM plugins WHERE slug = ? ORDER BY id")
        .all(slug) as Array<{ id: number }>
    ).map((item) => item.id);
  } finally {
    database.close();
  }
}

function yankTargetUrls(candidatePluginIds: number[]): string[] {
  return candidatePluginIds.map(
    (pluginId) => `/plugin/${pluginId}?tab=versions`,
  );
}

function readCleanupNotifications(
  candidatePluginIds: number[],
): CleanupAudit["notifications"] {
  const targetUrls = yankTargetUrls(candidatePluginIds);
  if (targetUrls.length === 0) return [];
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    return database
      .prepare(
        `SELECT id, type, target_url, dismissed_at
         FROM notifications
         WHERE type = 'version.yanked'
           AND target_url IN (${targetUrls.map(() => "?").join(",")})
         ORDER BY id`,
      )
      .all(...targetUrls) as CleanupAudit["notifications"];
  } finally {
    database.close();
  }
}

function readCleanupAudit(
  slug: string,
  submissionId: number,
  candidatePluginIds: number[],
): CleanupAudit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const pluginIds = (
      database
        .prepare("SELECT id FROM plugins WHERE slug = ? ORDER BY id")
        .all(slug) as Array<{ id: number }>
    ).map((item) => item.id);
    const versionPluginIds = candidatePluginIds.length
      ? (
          database
            .prepare(
              `SELECT plugin_id FROM versions
               WHERE plugin_id IN (${candidatePluginIds.map(() => "?").join(",")})
               ORDER BY id`,
            )
            .all(...candidatePluginIds) as Array<{ plugin_id: number }>
        ).map((item) => item.plugin_id)
      : [];
    const submission = database
      .prepare("SELECT plugin_id FROM plugin_submissions WHERE id = ?")
      .get(submissionId) as { plugin_id: number | null } | undefined;
    const integrity = database.prepare("PRAGMA integrity_check").get() as {
      integrity_check: string;
    };
    return {
      pluginIds,
      versionPluginIds,
      submissionPluginId: submission?.plugin_id ?? null,
      notifications: readCleanupNotifications(candidatePluginIds),
      integrity: integrity.integrity_check,
      foreignKeyViolations: database.prepare("PRAGMA foreign_key_check").all(),
    };
  } finally {
    database.close();
  }
}

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("lost yank response converges to one yanked version and no latest after explicit refresh", async ({
  browser,
  page,
  request,
}) => {
  test.setTimeout(180_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Yank response recovery ${unique}`;
  const yankReason = `Response was lost after the durable yank ${unique}.`;
  const expectedPayload = { reason: yankReason };
  let draft: Submission | null = null;
  let approved: Submission | null = null;
  let published: PluginVersion | null = null;
  let committedYank: YankResponse | null = null;
  let reviewerContext: BrowserContext | null = null;
  let authorToken: string | null = null;
  let notificationId: number | null = null;
  let yankPath: string | null = null;
  let routeInstalled = false;
  let listenersAttached = false;
  let interceptedCount = 0;
  let quietAfterLoss: string | null = null;
  let primaryError: Error | null = null;
  const cleanupFailures: Error[] = [];
  const yankLedger: YankLedgerEntry[] = [];
  const yankLedgerByRequest = new Map<Request, YankLedgerEntry>();
  const pendingYankRequests = new Set<Request>();
  const isYankPost = (browserRequest: Request) =>
    yankPath !== null &&
    browserRequest.method() === "POST" &&
    new URL(browserRequest.url()).pathname === yankPath;
  const onYankRequest = (browserRequest: Request) => {
    if (!isYankPost(browserRequest)) return;
    const entry: YankLedgerEntry = {
      method: browserRequest.method(),
      pathname: new URL(browserRequest.url()).pathname,
      body: browserRequest.postDataJSON(),
      responseStatuses: [],
      terminal: "pending",
      failureText: null,
    };
    yankLedger.push(entry);
    yankLedgerByRequest.set(browserRequest, entry);
    pendingYankRequests.add(browserRequest);
  };
  const onYankResponse = (browserResponse: Response) => {
    const entry = yankLedgerByRequest.get(browserResponse.request());
    if (entry) entry.responseStatuses.push(browserResponse.status());
  };
  const finishYankRequest = (
    browserRequest: Request,
    terminal: "finished" | "failed",
  ) => {
    const entry = yankLedgerByRequest.get(browserRequest);
    if (!entry || entry.terminal !== "pending") return;
    entry.terminal = terminal;
    entry.failureText =
      terminal === "failed"
        ? (browserRequest.failure()?.errorText ?? "unknown request failure")
        : null;
    pendingYankRequests.delete(browserRequest);
  };
  const onYankFinished = (browserRequest: Request) =>
    finishYankRequest(browserRequest, "finished");
  const onYankFailed = (browserRequest: Request) =>
    finishYankRequest(browserRequest, "failed");
  const ledgerSnapshot = () =>
    JSON.stringify({
      pending: pendingYankRequests.size,
      entries: yankLedger,
    });
  const assertYankLifecycleStable = () => {
    expect(
      quietAfterLoss,
      "The post-loss yank lifecycle baseline must exist",
    ).not.toBeNull();
    expect(pendingYankRequests.size).toBe(0);
    expect(interceptedCount).toBe(1);
    expect(ledgerSnapshot()).toBe(quietAfterLoss);
  };

  try {
    await test.step("create, approve, and publish an exclusive real-GitHub fixture", async () => {
      await loginThroughOry(page, accounts.alice, "/upload");
      authorToken = await marketToken(page);
      draft = await apiJson<Submission>(
        page,
        "POST",
        "/review/submissions/drafts",
        {
          repo_url: repositoryUrl,
          plugin_name: pluginName,
          plugin_slug: pluginSlug,
          description: `Real yank response-loss fixture ${unique}.`,
          short_description: "Yank response-loss recovery E2E.",
          zone_slug: "function",
          tags: ["E2E"],
          submitted_ref: repositoryCommit,
          resolved_commit: repositoryCommit,
          commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
          license_name: "MIT",
          metadata: { source: "yank_response_recovery_e2e" },
        },
        201,
      );
      const submitted = await submitWithBoundedGithubRetry(page, draft.id);
      expect(submitted).toMatchObject({ status: "submitted", decision: null });
      expect(submitted.current_snapshot_id).toBeTruthy();

      await ensurePluginAdminReviewer(
        browser,
        accounts.root,
        accounts.reviewer,
      );
      reviewerContext = await browser.newContext();
      const reviewerPage = await reviewerContext.newPage();
      await loginThroughOry(reviewerPage, accounts.reviewer, "/admin");
      const started = await apiJson<Submission>(
        reviewerPage,
        "POST",
        `/admin/review/submissions/${submitted.id}/start`,
        { note: "Start real yank response-loss fixture review." },
      );
      await apiJson(
        reviewerPage,
        "POST",
        `/admin/review/submissions/${submitted.id}/snapshots/${submitted.current_snapshot_id}/checks/plugin.verify/jobs`,
        undefined,
        202,
      );
      runOneReviewJob("playwright-yank-response-loss");
      const gate = await apiJson<ReviewApprovalGate>(
        reviewerPage,
        "GET",
        `/admin/review/submissions/${submitted.id}/approval-gate`,
      );
      expect(gate).toMatchObject({
        status: "ready",
        can_approve: true,
        blockers: [],
      });
      approved = await apiJson<Submission>(
        reviewerPage,
        "POST",
        `/admin/review/cases/${started.current_review_case_id}/approve`,
        {
          summary:
            "Real review completed before yank response-loss verification.",
          force: false,
        },
      );
      expect(approved).toMatchObject({
        status: "closed",
        decision: "approved",
      });
      expect(approved.plugin_id).toBeTruthy();

      published = await apiJson<PluginVersion>(
        page,
        "POST",
        `/plugins/${approved.plugin_id}/versions/publish-from-release`,
        {
          release_url: releaseUrl,
          channel: "stable",
          changelog: `Publish the exclusive yank fixture ${unique}.`,
        },
        201,
      );
      expect(published).toMatchObject({
        plugin_id: approved.plugin_id,
        version: "0.1.0",
        channel: "stable",
        is_latest: true,
        yanked_at: null,
        package_sha256: expectedPackageSha256,
        release_url: releaseUrl,
        source_commit: null,
      });
    });

    const draftFixture = requireValue<Submission>(draft, "created draft");
    const approvedFixture = requireValue<Submission>(approved, "approved submission");
    const publishedFixture = requireValue<PluginVersion>(published, "published version");
    const pluginId = requireValue<number>(approvedFixture.plugin_id, "approved plugin id");
    const versionId = publishedFixture.id;
    yankPath = `/api/v1/plugins/${pluginId}/versions/${versionId}/yank`;
    const yankRoutePattern = `**${yankPath}`;

    await test.step("commit one real yank, then lose only its browser response", async () => {
      await page.goto(`/#/plugin/${pluginId}?tab=versions`);
      await expect(
        page.getByRole("heading", { name: pluginName }).first(),
      ).toBeVisible();
      const yankButton = page.getByRole("button", {
        name: "撤回",
        exact: true,
      });
      await expect(yankButton).toHaveCount(1);
      await yankButton.click();
      const yankDialog = page.getByRole("dialog", { name: "撤回 v0.1.0" });
      await expect(yankDialog).toBeVisible();
      await yankDialog.getByLabel("撤回原因（1-500 字）").fill(yankReason);

      page.on("request", onYankRequest);
      page.on("response", onYankResponse);
      page.on("requestfinished", onYankFinished);
      page.on("requestfailed", onYankFailed);
      listenersAttached = true;

      let resolveYankResult!: (result: YankRouteResult) => void;
      let rejectYankResult!: (error: unknown) => void;
      const yankResultPromise = new Promise<YankRouteResult>(
        (resolve, reject) => {
          resolveYankResult = resolve;
          rejectYankResult = reject;
        },
      );
      await page.route(yankRoutePattern, async (route) => {
        if (!isYankPost(route.request())) {
          await route.continue();
          return;
        }
        interceptedCount += 1;
        try {
          const upstream = await route.fetch({ timeout: 30_000 });
          const body = await upstream.text();
          if (upstream.status() !== 200) {
            await route.fulfill({ response: upstream, body });
            resolveYankResult({ ok: false, status: upstream.status(), body });
            return;
          }
          const transition = JSON.parse(body) as YankResponse;
          await route.abort("connectionreset");
          resolveYankResult({ ok: true, transition });
        } catch (error) {
          await route.abort("failed").catch(() => undefined);
          rejectYankResult(error);
        }
      });
      routeInstalled = true;

      const confirmButton = yankDialog.getByRole("button", {
        name: "确认撤回",
        exact: true,
      });
      await confirmButton.click();
      const yankResult = await yankResultPromise;
      if (!yankResult.ok) {
        throw new Error(
          `real yank returned ${yankResult.status}: ${yankResult.body}`,
        );
      }
      committedYank = yankResult.transition;
      await expect.poll(() => yankLedger[0]?.terminal).toBe("failed");
      expect(committedYank).toMatchObject({
        yanked: {
          id: versionId,
          plugin_id: pluginId,
          version: "0.1.0",
          channel: "stable",
          is_latest: false,
          yanked_reason: yankReason,
          package_sha256: expectedPackageSha256,
          release_url: releaseUrl,
        },
        promoted: null,
      });
      expect(committedYank.yanked.yanked_at).toBeTruthy();
      await expect(
        page.getByText("Failed to fetch", { exact: true }),
      ).toBeVisible();
      await expect(yankDialog).toBeVisible();
      await expect(confirmButton).toBeEnabled();
      await expect.poll(() => pendingYankRequests.size).toBe(0);
      expect(yankLedger).toEqual([
        expect.objectContaining({
          method: "POST",
          pathname: yankPath,
          body: expectedPayload,
          responseStatuses: [],
          terminal: "failed",
          failureText: expect.stringMatching(/ERR_CONNECTION_RESET|ERR_FAILED/),
        }),
      ]);

      quietAfterLoss = ledgerSnapshot();
      await new Promise((resolve) => setTimeout(resolve, 750));
      assertYankLifecycleStable();

      await yankDialog
        .getByRole("button", { name: "取消", exact: true })
        .click();
      await expect(yankDialog).toBeHidden();
      const refreshResponsePromise = page.waitForResponse(
        (response) =>
          response.request().method() === "GET" &&
          new URL(response.url()).pathname ===
            `/api/v1/plugins/${pluginId}/versions/manage`,
      );
      await page.getByRole("button", { name: "刷新", exact: true }).click();
      const refreshResponse = await refreshResponsePromise;
      expect(refreshResponse.status(), await refreshResponse.text()).toBe(200);
      await expect(page.getByText("已撤回", { exact: true })).toHaveCount(1);
      await expect(
        page.getByText(`撤回原因：${yankReason}`, { exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "撤回", exact: true }),
      ).toHaveCount(0);
      assertYankLifecycleStable();
    });

    const committedYankFixture = requireValue<YankResponse>(
      committedYank,
      "committed yank transition",
    );

    await test.step("publish dialog keeps the yanked release visible but unavailable", async () => {
      const releaseCandidates = await apiJson<ReleaseCandidate[]>(
        page,
        "GET",
        `/plugins/${pluginId}/versions/release-candidates`,
      );
      expect(
        releaseCandidates.find((candidate) => candidate.release_url === releaseUrl),
      ).toMatchObject({
        tag_name: "v0.1.0",
        has_package_asset: true,
        publication_state: "yanked",
        existing_version_id: versionId,
        yanked_reason: yankReason,
      });

      const publishDialog = page.getByRole("dialog", { name: "发布新版本" });
      try {
        await page.getByRole("button", { name: "发布新版本" }).click();
        await expect(publishDialog).toBeVisible();
        await expect(
          publishDialog.getByLabel("GitHub Release URL"),
        ).toHaveValue("");
        await expect(
          publishDialog.getByText(
            "包含插件包资产的 Release 均已发布或撤回，请在 GitHub 创建新版本号。",
            { exact: true },
          ),
        ).toBeVisible();
        await expect(
          publishDialog.getByText(
            `v0.1.0（已撤回，不可重发）：撤回原因：${yankReason}。请修复后在 GitHub 创建新版本号。`,
            { exact: true },
          ),
        ).toBeVisible();

        await publishDialog.getByRole("combobox").first().click();
        const yankedOption = page.getByRole("option", {
          name: "v0.1.0（已撤回，不可重发）",
          exact: true,
        });
        await expect(yankedOption).toHaveAttribute("data-disabled", "");
        await page.keyboard.press("Escape");
        await publishDialog.getByRole("button", { name: "取消" }).click();
        await expect(publishDialog).toBeHidden();
      } finally {
        if (await publishDialog.isVisible().catch(() => false)) {
          await page.keyboard.press("Escape").catch(() => undefined);
          await page.keyboard.press("Escape").catch(() => undefined);
        }
      }
    });

    await test.step("management UI, public APIs, and SQLite expose one yanked version and no latest", async () => {
      const managementVersions = await apiJson<PluginVersion[]>(
        page,
        "GET",
        `/plugins/${pluginId}/versions/manage?include_yanked=true`,
      );
      expect(managementVersions).toEqual([
        expect.objectContaining({
          id: publishedFixture.id,
          is_latest: false,
          yanked_at: committedYankFixture.yanked.yanked_at,
          yanked_reason: yankReason,
          package_sha256: expectedPackageSha256,
        }),
      ]);

      const publicHistoryResponse = await request.get(
        `${API_BASE_URL}/plugins/${pluginId}/versions?include_yanked=true`,
        { timeout: 30_000 },
      );
      expect(publicHistoryResponse.status()).toBe(200);
      expect((await publicHistoryResponse.json()) as PluginVersion[]).toEqual(
        managementVersions,
      );
      const activeHistoryResponse = await request.get(
        `${API_BASE_URL}/plugins/${pluginId}/versions`,
        { timeout: 30_000 },
      );
      expect(activeHistoryResponse.status()).toBe(200);
      expect(await activeHistoryResponse.json()).toEqual([]);

      const latestResponse = await request.get(
        `${API_BASE_URL}/plugins/${pluginId}/versions/latest`,
        { timeout: 30_000 },
      );
      const latestBody = await latestResponse.text();
      expect(latestResponse.status(), latestBody).toBe(404);
      expect(JSON.parse(latestBody)).toMatchObject({
        code: "latest_version_not_found",
      });

      const pluginResponse = await request.get(
        `${API_BASE_URL}/plugins/${pluginId}`,
        { timeout: 30_000 },
      );
      expect(pluginResponse.status()).toBe(200);
      expect((await pluginResponse.json()) as PublicPlugin).toMatchObject({
        id: pluginId,
        name: pluginName,
        slug: pluginSlug,
        latest_version: null,
      });

      const notifications = await apiJson<Notification[]>(
        page,
        "GET",
        "/notifications?limit=100",
      );
      const yankNotifications = notifications.filter(
        (item) =>
          item.type === "version.yanked" &&
          item.target_url === `/plugin/${pluginId}?tab=versions`,
      );
      expect(yankNotifications).toEqual([
        expect.objectContaining({
          content: yankReason,
          dismissed_at: null,
        }),
      ]);
      notificationId = yankNotifications[0]?.id ?? null;
      expect(notificationId).not.toBeNull();

      const audit = readPersistedAudit(pluginId, draftFixture.id);
      expect(audit.integrity).toBe("ok");
      expect(audit.foreignKeyViolations).toEqual([]);
      expect(audit.latestCount).toBe(0);
      expect(audit.plugin).toEqual([
        expect.objectContaining({
          id: pluginId,
          slug: pluginSlug,
          repo_url: repositoryUrl,
        }),
      ]);
      expect(audit.plugin[0]?.status.toLowerCase()).toBe("approved");
      expect(audit.submission).toHaveLength(1);
      expect(audit.submission[0]).toMatchObject({
        id: draftFixture.id,
        plugin_id: pluginId,
      });
      expect(audit.submission[0]?.status.toLowerCase()).toBe("closed");
      expect(audit.submission[0]?.decision?.toLowerCase()).toBe("approved");
      expect(audit.versions).toEqual([
        expect.objectContaining({
          id: publishedFixture.id,
          plugin_id: pluginId,
          version: "0.1.0",
          channel: "stable",
          is_latest: 0,
          yanked_reason: yankReason,
          yanked_by: draftFixture.author_id,
          package_sha256: expectedPackageSha256,
          release_url: releaseUrl,
          source_commit: null,
        }),
      ]);
      expect(audit.versions[0]?.yanked_at?.replace(" ", "T")).toBe(
        committedYankFixture.yanked.yanked_at,
      );
      expect(audit.notifications).toEqual([
        expect.objectContaining({
          id: notificationId,
          type: "version.yanked",
          content: yankReason,
          target_url: `/plugin/${pluginId}?tab=versions`,
          dismissed_at: null,
        }),
      ]);
      assertYankLifecycleStable();
    });

    if (notificationId !== null) {
      await apiJson(page, "POST", `/notifications/${notificationId}/dismiss`);
    }
    assertYankLifecycleStable();
    const deleteResponse = await page
      .context()
      .request.delete(`${API_BASE_URL}/plugins/${pluginId}`, {
        headers: { authorization: `Bearer ${authorToken}` },
        timeout: 5_000,
      });
    const deleteBody = await deleteResponse.text();
    expect(deleteResponse.status(), deleteBody).toBe(200);
    expect(JSON.parse(deleteBody)).toEqual({
      success: true,
      message: "插件已删除",
    });

    expect(
      (
        await request.get(`${API_BASE_URL}/plugins/${pluginId}`, {
          timeout: 5_000,
        })
      ).status(),
    ).toBe(404);
    expect(
      (
        await request.get(
          `${API_BASE_URL}/plugins/${pluginId}/versions?include_yanked=true`,
          { timeout: 5_000 },
        )
      ).status(),
    ).toBe(404);
    const cleanedSubmission = await apiJson<Submission>(
      page,
      "GET",
      `/review/submissions/${draftFixture.id}`,
    );
    expect(cleanedSubmission.plugin_id).toBeNull();
    const cleanedAudit = readPersistedAudit(pluginId, draftFixture.id);
    expect(cleanedAudit.plugin).toEqual([]);
    expect(cleanedAudit.versions).toEqual([]);
    expect(cleanedAudit.latestCount).toBe(0);
    expect(cleanedAudit.submission).toEqual([
      expect.objectContaining({ id: draftFixture.id, plugin_id: null }),
    ]);
    expect(cleanedAudit.notifications).toEqual([
      expect.objectContaining({
        id: notificationId,
        dismissed_at: expect.any(String),
      }),
    ]);
    expect(cleanedAudit.integrity).toBe("ok");
    expect(cleanedAudit.foreignKeyViolations).toEqual([]);
    assertYankLifecycleStable();
  } catch (error) {
    primaryError = normalizeError(error, "yank response-loss main flow failed");
  } finally {
    if (quietAfterLoss !== null) {
      try {
        assertYankLifecycleStable();
      } catch (error) {
        cleanupFailures.push(
          new Error(
            `yank lifecycle changed during cleanup: ${error instanceof Error ? error.message : String(error)}`,
          ),
        );
      }
    }
    if (routeInstalled && yankPath !== null) {
      await collectCleanupFailure(
        cleanupFailures,
        "remove yank response-loss route",
        () => page.unroute(`**${yankPath}`),
      );
    }
    if (listenersAttached) {
      page.off("request", onYankRequest);
      page.off("response", onYankResponse);
      page.off("requestfinished", onYankFinished);
      page.off("requestfailed", onYankFailed);
    }
    const cleanupReviewerContext = retainNullable<BrowserContext>(reviewerContext);
    if (cleanupReviewerContext !== null) {
      await collectCleanupFailure(
        cleanupFailures,
        "close reviewer browser context",
        () => cleanupReviewerContext.close({ reason: "yank E2E cleanup" }),
      );
    }

    const cleanupDraft = retainNullable<Submission>(draft);
    const cleanupApproved = retainNullable<Submission>(approved);
    const cleanupPublished = retainNullable<PluginVersion>(published);
    if (cleanupDraft !== null) {
      const candidatePluginIds = new Set<number>();
      if (cleanupApproved?.plugin_id)
        candidatePluginIds.add(cleanupApproved.plugin_id);
      if (cleanupPublished?.plugin_id)
        candidatePluginIds.add(cleanupPublished.plugin_id);
      try {
        for (const pluginId of readPluginIdsForSlug(pluginSlug)) {
          candidatePluginIds.add(pluginId);
        }
      } catch (error) {
        cleanupFailures.push(
          new Error(
            `discover plugin cleanup targets: ${error instanceof Error ? error.message : String(error)}`,
          ),
        );
      }

      const candidatePluginIdList = [...candidatePluginIds];
      const candidateTargetUrls = new Set(
        yankTargetUrls(candidatePluginIdList),
      );
      let apiYankNotifications: Notification[] = [];
      if (authorToken === null) {
        cleanupFailures.push(
          new Error("discover yank notifications: author token is missing"),
        );
      } else {
        await collectCleanupFailure(
          cleanupFailures,
          "discover yank notifications via API",
          async () => {
            const response = await request.get(
              `${API_BASE_URL}/notifications?limit=100`,
              {
                headers: { authorization: `Bearer ${authorToken}` },
                timeout: 5_000,
              },
            );
            const body = await response.text();
            if (response.status() !== 200) {
              throw new Error(`expected 200, got ${response.status()}: ${body}`);
            }
            apiYankNotifications = (JSON.parse(body) as Notification[]).filter(
              (item) =>
                item.type === "version.yanked" &&
                item.target_url !== null &&
                candidateTargetUrls.has(item.target_url),
            );
          },
        );
      }

      let sqliteYankNotifications: CleanupAudit["notifications"] = [];
      try {
        sqliteYankNotifications = readCleanupNotifications(candidatePluginIdList);
      } catch (error) {
        cleanupFailures.push(
          new Error(
            `discover yank notifications via SQLite: ${error instanceof Error ? error.message : String(error)}`,
            { cause: error },
          ),
        );
      }
      const discoveredYankNotifications = new Map<
        number,
        Notification | CleanupAudit["notifications"][number]
      >();
      for (const item of sqliteYankNotifications) {
        discoveredYankNotifications.set(item.id, item);
      }
      for (const item of apiYankNotifications) {
        discoveredYankNotifications.set(item.id, item);
      }

      if (authorToken !== null) {
        for (const item of discoveredYankNotifications.values()) {
          if (item.dismissed_at !== null) continue;
          await collectCleanupFailure(
            cleanupFailures,
            `dismiss yank notification ${item.id}`,
            async () => {
              const response = await request.post(
                `${API_BASE_URL}/notifications/${item.id}/dismiss`,
                {
                  headers: { authorization: `Bearer ${authorToken}` },
                  timeout: 5_000,
                },
              );
              const body = await response.text();
              if (response.status() !== 200) {
                throw new Error(
                  `expected 200, got ${response.status()}: ${body}`,
                );
              }
              const dismissed = JSON.parse(body) as Notification;
              if (
                dismissed.type !== "version.yanked" ||
                dismissed.target_url === null ||
                !candidateTargetUrls.has(dismissed.target_url) ||
                dismissed.dismissed_at === null
              ) {
                throw new Error(`unexpected dismiss response: ${body}`);
              }
            },
          );
        }
      }

      if (authorToken === null) {
        cleanupFailures.push(new Error("submission cleanup: author token is missing"));
      } else {
        for (const pluginId of candidatePluginIds) {
          await collectCleanupFailure(
            cleanupFailures,
            `delete plugin ${pluginId}`,
            async () => {
              const response = await request.delete(
                `${API_BASE_URL}/plugins/${pluginId}`,
                {
                  headers: { authorization: `Bearer ${authorToken}` },
                  timeout: 5_000,
                },
              );
              const body = await response.text();
              if (![200, 404].includes(response.status())) {
                throw new Error(
                  `expected 200 or 404, got ${response.status()}: ${body}`,
                );
              }
            },
          );
        }

        await collectCleanupFailure(
          cleanupFailures,
          `withdraw submission ${cleanupDraft.id}`,
          async () => {
            const response = await request.post(
              `${API_BASE_URL}/review/submissions/${cleanupDraft.id}/withdraw`,
              {
                headers: { authorization: `Bearer ${authorToken}` },
                data: {
                  note: "Cleanup of interrupted yank response-loss fixture.",
                },
                timeout: 5_000,
              },
            );
            const body = await response.text();
            const alreadyClosed =
              [400, 409].includes(response.status()) &&
              [
                "已关闭的申请不能撤回",
                "申请状态已变化，已关闭的申请不能撤回",
              ].includes((JSON.parse(body) as { detail?: string }).detail ?? "");
            if (response.status() !== 200 && !alreadyClosed) {
              throw new Error(
                `expected 200 or already-closed 400, got ${response.status()}: ${body}`,
              );
            }
          },
        );

        await collectCleanupFailure(
          cleanupFailures,
          `verify submission ${cleanupDraft.id} cleanup via API`,
          async () => {
            const response = await request.get(
              `${API_BASE_URL}/review/submissions/${cleanupDraft.id}`,
              {
                headers: { authorization: `Bearer ${authorToken}` },
                timeout: 5_000,
              },
            );
            const body = await response.text();
            if (response.status() !== 200) {
              throw new Error(`expected 200, got ${response.status()}: ${body}`);
            }
            const submission = JSON.parse(body) as Submission;
            if (submission.plugin_id !== null) {
              throw new Error(`plugin_id is still ${submission.plugin_id}`);
            }
          },
        );
      }

      for (const pluginId of candidatePluginIds) {
        await collectCleanupFailure(
          cleanupFailures,
          `verify plugin ${pluginId} is absent via API`,
          async () => {
            const response = await request.get(`${API_BASE_URL}/plugins/${pluginId}`, {
              timeout: 5_000,
            });
            const body = await response.text();
            if (response.status() !== 404) {
              throw new Error(`expected 404, got ${response.status()}: ${body}`);
            }
          },
        );
      }

      await collectCleanupFailure(
        cleanupFailures,
        "verify final SQLite cleanup",
        async () => {
          const audit = readCleanupAudit(
            pluginSlug,
            cleanupDraft.id,
            candidatePluginIdList,
          );
          expect(audit.pluginIds).toEqual([]);
          expect(audit.versionPluginIds).toEqual([]);
          expect(audit.submissionPluginId).toBeNull();
          expect(audit.notifications.map((item) => item.id)).toEqual(
            [...discoveredYankNotifications.keys()].sort((left, right) => left - right),
          );
          if (notificationId !== null) {
            expect(audit.notifications.map((item) => item.id)).toContain(
              notificationId,
            );
          }
          expect(
            audit.notifications.filter((item) => item.dismissed_at === null),
          ).toEqual([]);
          expect(
            audit.notifications.every(
              (item) =>
                item.type === "version.yanked" &&
                item.target_url !== null &&
                candidateTargetUrls.has(item.target_url),
            ),
          ).toBe(true);
          expect(audit.integrity).toBe("ok");
          expect(audit.foreignKeyViolations).toEqual([]);
        },
      );
    }

  }
  if (primaryError !== null && cleanupFailures.length > 0) {
    throw new AggregateError(
      [primaryError, ...cleanupFailures],
      `yank response-loss main flow and cleanup failed in ${cleanupFailures.length} cleanup place(s)`,
      { cause: primaryError },
    );
  }
  if (primaryError !== null) throw primaryError;
  if (cleanupFailures.length > 0) {
    throw new AggregateError(
      cleanupFailures,
      `yank response-loss cleanup failed in ${cleanupFailures.length} place(s)`,
    );
  }
});
