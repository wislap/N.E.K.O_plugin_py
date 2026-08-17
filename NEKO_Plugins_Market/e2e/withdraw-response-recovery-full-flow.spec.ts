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
} from "./market-auth-helpers";

type SubmissionSnapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  resolved_commit: string | null;
  plugin_name: string;
  plugin_slug: string;
};

type ReviewCase = {
  id: number;
  snapshot_id: number;
  status: "open" | "closed";
  decision: "approved" | "rejected" | "canceled" | "superseded" | null;
  decision_summary?: string | null;
  closed_by?: number | null;
  closed_at?: string | null;
};

type ReviewEvent = {
  id: number;
  event_type: string;
  case_id: number | null;
  payload: Record<string, unknown>;
};

type Submission = {
  id: number;
  author_id: number;
  status: "draft" | "submitted" | "in_review" | "closed";
  decision: "approved" | "rejected" | "canceled" | "superseded" | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
  closed_at: string | null;
  current_snapshot: SubmissionSnapshot | null;
  current_review_case?: ReviewCase | null;
  snapshots?: SubmissionSnapshot[];
  review_cases?: ReviewCase[];
  events?: ReviewEvent[];
};

type Workspace = {
  submission: Submission;
  overview: {
    current_revision: number;
    next_actor: string;
    action_count: number;
  };
  revisions: Array<{
    snapshot: SubmissionSnapshot;
    review_status: "open" | "closed" | null;
    decision: "approved" | "rejected" | "canceled" | "superseded" | null;
  }>;
  activity: {
    raw_count: number;
    total_raw_count: number;
    groups: Array<{
      items: Array<{
        kind: string;
        source_id: number;
        case_id: number | null;
        metadata: Record<string, unknown>;
      }>;
    }>;
  };
};

type TimelineItem = {
  kind: string;
  source_id: number;
  case_id: number | null;
  actor_role: string;
  metadata: Record<string, unknown>;
};

type Notification = {
  id: number;
  type: string;
  title: string;
  content: string;
  target_url: string | null;
  is_read: boolean;
  read_at: string | null;
  dismissed_at: string | null;
};

type WithdrawLedgerEntry = {
  method: string;
  pathname: string;
  body: unknown;
  responseStatuses: number[];
  terminal: "pending" | "finished" | "failed";
  failureText: string | null;
};

type WithdrawRouteResult =
  | { ok: true; submission: Submission }
  | { ok: false; status: number; body: string };

type PersistedAudit = {
  submission: Array<{
    id: number;
    status: string;
    decision: string | null;
    plugin_id: number | null;
    current_snapshot_id: number;
    current_review_case_id: number | null;
    closed_at: string;
  }>;
  snapshots: Array<{
    id: number;
    revision_number: number;
    resolved_commit: string;
    plugin_slug: string;
  }>;
  reviewCases: Array<{
    id: number;
    snapshot_id: number;
    status: string;
    decision: string | null;
    decision_summary: string | null;
    closed_by: number;
    closed_at: string;
  }>;
  events: Array<{
    id: number;
    event_type: string;
    case_id: number | null;
    note: string | null;
    snapshot_id: number | null;
    review_job_id: number | null;
  }>;
  reviewJobs: Array<{ id: number; snapshot_id: number; status: string }>;
  plugins: Array<{ id: number; slug: string; repo_url: string | null }>;
  notifications: Array<{
    id: number;
    type: string;
    title: string;
    content: string;
    target_url: string | null;
    dedupe_key: string;
    is_read: number;
    read_at: string | null;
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
  "https://github.com/wislap/n.e.k.o_plugin_e2e_manual_demo";
const repositoryCommit = "adaa975488e2805c983de82570e01035865f0408";
const pluginSlug = "e2e_manual_demo";
const marketRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "..",
);
const databasePath =
  process.env.E2E_MARKET_DATABASE_PATH ??
  path.join(marketRoot, "plugin_market.db");
const CLEANUP_REQUEST_TIMEOUT_MS = 5_000;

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
          data: { note: "Submit before withdraw response-loss verification." },
          timeout: 30_000,
        },
      );
    lastStatus = response.status();
    lastBody = await response.text();
    if (lastStatus === 200) return JSON.parse(lastBody) as Submission;
    if (
      lastStatus !== 400 ||
      !lastBody.includes("GitHub commit 解析暂时失败")
    ) {
      break;
    }
    test.info().annotations.push({
      type: "github-network-retry",
      description: `submit attempt ${attempt} hit a transient GitHub resolution failure`,
    });
    if (attempt < 3) {
      await new Promise((resolve) => setTimeout(resolve, attempt * 500));
    }
  }
  expect(lastStatus, `submit response: ${lastBody}`).toBe(200);
  throw new Error("unreachable");
}

function normalizedUtc(value: string): string {
  const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value);
  const parseable = hasTimezone ? value : `${value.replace(" ", "T")}Z`;
  return new Date(parseable).toISOString();
}

function requireValue<T>(value: T | null, label: string): T {
  if (value === null) throw new Error(`${label} is unavailable`);
  return value;
}

function retainNullable<T>(value: T | null): T | null {
  return value;
}

function readPersistedAudit(
  submissionId: number,
  pluginSlug: string,
): PersistedAudit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submission = database
      .prepare(
        `
          SELECT id, status, decision, plugin_id, current_snapshot_id,
                 current_review_case_id, closed_at
          FROM plugin_submissions
          WHERE id = ?
        `,
      )
      .all(submissionId) as PersistedAudit["submission"];
    const snapshots = database
      .prepare(
        `
          SELECT id, revision_number, resolved_commit, plugin_slug
          FROM plugin_submission_snapshots
          WHERE submission_id = ?
          ORDER BY revision_number
        `,
      )
      .all(submissionId) as PersistedAudit["snapshots"];
    const reviewCases = database
      .prepare(
        `
          SELECT id, snapshot_id, status, decision, decision_summary,
                 closed_by, closed_at
          FROM plugin_review_cases
          WHERE submission_id = ?
          ORDER BY id
        `,
      )
      .all(submissionId) as PersistedAudit["reviewCases"];
    const events = database
      .prepare(
        `
          SELECT id, event_type, case_id,
                 json_extract(payload, '$.note') AS note,
                 json_extract(payload, '$.snapshot_id') AS snapshot_id,
                 json_extract(payload, '$.review_job_id') AS review_job_id
          FROM plugin_review_events
          WHERE submission_id = ?
          ORDER BY id
        `,
      )
      .all(submissionId) as PersistedAudit["events"];
    const reviewJobs = database
      .prepare(
        `
          SELECT job.id, job.snapshot_id, job.status
          FROM plugin_review_jobs AS job
          JOIN plugin_submission_snapshots AS snapshot ON snapshot.id = job.snapshot_id
          WHERE snapshot.submission_id = ?
          ORDER BY job.id
        `,
      )
      .all(submissionId) as PersistedAudit["reviewJobs"];
    const plugins = database
      .prepare(
        `
          SELECT id, slug, repo_url
          FROM plugins
          WHERE slug = ? OR repo_url = ?
          ORDER BY id
        `,
      )
      .all(pluginSlug, repositoryUrl) as PersistedAudit["plugins"];
    const notifications = database
      .prepare(
        `
          SELECT notification.id, notification.type, notification.title,
                 notification.content, notification.target_url,
                 notification.dedupe_key, notification.is_read,
                 notification.read_at, notification.dismissed_at
          FROM notifications AS notification
          JOIN plugin_submissions AS submission
            ON submission.author_id = notification.user_id
          WHERE submission.id = ?
            AND notification.dedupe_key LIKE ?
          ORDER BY notification.id
        `,
      )
      .all(
        submissionId,
        `review:${submissionId}:%`,
      ) as PersistedAudit["notifications"];
    const integrity = database.prepare("PRAGMA integrity_check").get() as {
      integrity_check: string;
    };
    const foreignKeyViolations = database
      .prepare("PRAGMA foreign_key_check")
      .all();
    return {
      submission,
      snapshots,
      reviewCases,
      events,
      reviewJobs,
      plugins,
      notifications,
      integrity: integrity.integrity_check,
      foreignKeyViolations,
    };
  } finally {
    database.close();
  }
}

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("a lost author-withdraw response converges after explicitly re-entering My Plugins", async ({
  browser,
  page,
}) => {
  test.setTimeout(180_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Withdraw response recovery ${unique}`;
  const submitNote = "Submit before withdraw response-loss verification.";
  const startNote = "Open a real case before author withdraw response loss.";
  const withdrawNote = "作者从投稿详情撤回";
  const expectedPayload = { note: withdrawNote };
  let draft: Submission | null = null;
  let reviewerContext: BrowserContext | null = null;
  let reviewerPage: Page | null = null;
  let authorToken: string | null = null;
  let reviewCaseId: number | null = null;
  let notificationId: number | null = null;
  let withdrawPath: string | null = null;
  let routeInstalled = false;
  let listenersAttached = false;
  let committedWithdraw: Submission | null = null;
  let dismissedNotification: Notification | null = null;
  let primaryError: unknown = null;
  const cleanupErrors: Error[] = [];
  const captureCleanup = async (
    label: string,
    action: () => Promise<unknown>,
  ) => {
    try {
      await action();
    } catch (error) {
      cleanupErrors.push(
        new Error(
          `${label}: ${error instanceof Error ? error.message : String(error)}`,
        ),
      );
    }
  };
  let quietAfterLoss: string | null = null;
  let interceptedCount = 0;
  const ledger: WithdrawLedgerEntry[] = [];
  const ledgerByRequest = new Map<Request, WithdrawLedgerEntry>();
  const pendingRequests = new Set<Request>();
  const isWithdrawPost = (browserRequest: Request) =>
    withdrawPath !== null &&
    browserRequest.method() === "POST" &&
    new URL(browserRequest.url()).pathname === withdrawPath;
  const onRequest = (browserRequest: Request) => {
    if (!isWithdrawPost(browserRequest)) return;
    const entry: WithdrawLedgerEntry = {
      method: browserRequest.method(),
      pathname: new URL(browserRequest.url()).pathname,
      body: browserRequest.postDataJSON(),
      responseStatuses: [],
      terminal: "pending",
      failureText: null,
    };
    ledger.push(entry);
    ledgerByRequest.set(browserRequest, entry);
    pendingRequests.add(browserRequest);
  };
  const onResponse = (browserResponse: Response) => {
    const entry = ledgerByRequest.get(browserResponse.request());
    if (entry) entry.responseStatuses.push(browserResponse.status());
  };
  const settleRequest = (
    browserRequest: Request,
    terminal: "finished" | "failed",
  ) => {
    const entry = ledgerByRequest.get(browserRequest);
    if (!entry || entry.terminal !== "pending") return;
    entry.terminal = terminal;
    entry.failureText =
      terminal === "failed"
        ? (browserRequest.failure()?.errorText ?? "unknown request failure")
        : null;
    pendingRequests.delete(browserRequest);
  };
  const onRequestFinished = (browserRequest: Request) => {
    settleRequest(browserRequest, "finished");
  };
  const onRequestFailed = (browserRequest: Request) => {
    settleRequest(browserRequest, "failed");
  };
  const ledgerSnapshot = () =>
    JSON.stringify({
      interceptedCount,
      pending: pendingRequests.size,
      ledger,
    });
  const assertLifecycleStable = () => {
    expect(interceptedCount).toBe(1);
    expect(pendingRequests.size).toBe(0);
    expect(ledger).toHaveLength(1);
    if (quietAfterLoss !== null) {
      expect(ledgerSnapshot()).toBe(quietAfterLoss);
    }
  };

  try {
    await test.step("create one isolated in-review submission with a real open case", async () => {
      await loginThroughOry(page, accounts.alice, "/my/plugins");
      authorToken = await marketToken(page);
      draft = await apiJson<Submission>(
        page,
        "POST",
        "/review/submissions/drafts",
        {
          repo_url: repositoryUrl,
          plugin_name: pluginName,
          plugin_slug: pluginSlug,
          description: `Withdraw response-loss fixture ${unique}.`,
          short_description: "Author withdraw response-loss E2E.",
          zone_slug: "function",
          tags: ["E2E"],
          submitted_ref: repositoryCommit,
          resolved_commit: repositoryCommit,
          commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
          license_name: "MIT",
          metadata: { source: "withdraw_response_recovery_e2e" },
        },
        201,
      );
      const submitted = await submitWithBoundedGithubRetry(page, draft.id);
      expect(submitted).toMatchObject({
        status: "submitted",
        decision: null,
        plugin_id: null,
      });
      expect(submitted.current_snapshot_id).toBeTruthy();

      await ensurePluginAdminReviewer(
        browser,
        accounts.root,
        accounts.reviewer,
      );
      reviewerContext = await browser.newContext();
      reviewerPage = await reviewerContext.newPage();
      await loginThroughOry(reviewerPage, accounts.reviewer, "/admin");
      const started = await apiJson<Submission>(
        reviewerPage,
        "POST",
        `/admin/review/submissions/${submitted.id}/start`,
        { note: startNote },
      );
      reviewCaseId = started.current_review_case_id;
      expect(reviewCaseId).not.toBeNull();
      expect(started).toMatchObject({
        status: "in_review",
        decision: null,
        plugin_id: null,
        current_snapshot_id: submitted.current_snapshot_id,
        current_review_case: {
          id: reviewCaseId,
          snapshot_id: submitted.current_snapshot_id,
          status: "open",
          decision: null,
        },
      });

      const notifications = await apiJson<Notification[]>(
        page,
        "GET",
        "/notifications?limit=100",
      );
      const relevant = notifications.filter(
        (item) =>
          item.target_url === `/my/plugins?submission=${submitted.id}&section=overview` &&
          item.title === "插件申请已开始审核",
      );
      expect(relevant).toEqual([
        expect.objectContaining({
          type: "review_handoff",
          content: "审核员已接手你的插件申请，可在申请详情中查看进度。",
          dismissed_at: null,
        }),
      ]);
      notificationId = relevant[0]?.id ?? null;
      expect(notificationId).not.toBeNull();
    });

    const draftFixture = requireValue<Submission>(draft, "created draft");
    const submissionId = draftFixture.id;
    const snapshotId = requireValue<number>(
      draftFixture.current_snapshot_id,
      "current snapshot id",
    );
    const caseId = requireValue<number>(reviewCaseId, "review case id");
    withdrawPath = `/api/v1/review/submissions/${submissionId}/withdraw`;
    const routePattern = `**${withdrawPath}`;

    await test.step("commit one real withdraw and lose only its browser response", async () => {
      await page.goto(`/#/my/plugins?submission=${submissionId}`);
      const submissionDialog = page.getByRole("dialog", { name: pluginName });
      await expect(submissionDialog).toBeVisible();
      await expect(
        submissionDialog.getByText("审核流程中", { exact: true }),
      ).toBeVisible();
      await submissionDialog
        .getByRole("button", { name: "撤回", exact: true })
        .click();
      const confirmDialog = page.getByRole("alertdialog", {
        name: "确认撤回这条投稿？",
      });
      await expect(confirmDialog).toBeVisible();

      page.on("request", onRequest);
      page.on("response", onResponse);
      page.on("requestfinished", onRequestFinished);
      page.on("requestfailed", onRequestFailed);
      listenersAttached = true;

      let resolveRoute!: (result: WithdrawRouteResult) => void;
      let rejectRoute!: (error: unknown) => void;
      const routeResult = new Promise<WithdrawRouteResult>(
        (resolve, reject) => {
          resolveRoute = resolve;
          rejectRoute = reject;
        },
      );
      await page.route(routePattern, async (route) => {
        if (!isWithdrawPost(route.request())) {
          await route.continue();
          return;
        }
        interceptedCount += 1;
        try {
          const upstream = await route.fetch({ timeout: 30_000 });
          const body = await upstream.text();
          if (upstream.status() !== 200) {
            await route.fulfill({ response: upstream, body });
            resolveRoute({ ok: false, status: upstream.status(), body });
            return;
          }
          const submission = JSON.parse(body) as Submission;
          await route.abort("connectionreset");
          resolveRoute({ ok: true, submission });
        } catch (error) {
          rejectRoute(error);
          await route.abort("failed").catch(() => undefined);
        }
      });
      routeInstalled = true;

      const confirmButton = confirmDialog.getByRole("button", {
        name: "确认撤回",
        exact: true,
      });
      await confirmButton.click();
      const result = await routeResult;
      if (!result.ok) {
        throw new Error(
          `real withdraw returned ${result.status}: ${result.body}`,
        );
      }
      committedWithdraw = result.submission;
      await expect.poll(() => ledger[0]?.terminal).toBe("failed");
      expect(committedWithdraw).toMatchObject({
        id: submissionId,
        status: "closed",
        decision: "canceled",
        plugin_id: null,
        current_snapshot_id: snapshotId,
        current_review_case_id: caseId,
        current_review_case: {
          id: caseId,
          snapshot_id: snapshotId,
          status: "closed",
          decision: "canceled",
          decision_summary: withdrawNote,
          closed_by: committedWithdraw.author_id,
          closed_at: expect.any(String),
        },
        closed_at: expect.any(String),
      });
      await expect(
        page.getByText("Failed to fetch", { exact: true }),
      ).toBeVisible();
      await expect(confirmDialog).toBeVisible();
      await expect(confirmButton).toBeEnabled();
      await expect.poll(() => pendingRequests.size).toBe(0);
      expect(ledger).toEqual([
        expect.objectContaining({
          method: "POST",
          pathname: withdrawPath,
          body: expectedPayload,
          responseStatuses: [],
          terminal: "failed",
          failureText: expect.stringMatching(/ERR_CONNECTION_RESET|ERR_FAILED/),
        }),
      ]);

      quietAfterLoss = ledgerSnapshot();
      await new Promise((resolve) => setTimeout(resolve, 750));
      assertLifecycleStable();

      await confirmDialog
        .getByRole("button", { name: "继续保留", exact: true })
        .click();
      await expect(confirmDialog).toBeHidden();
      await page.reload();
      const refreshedDialog = page.getByRole("dialog", { name: pluginName });
      await expect(refreshedDialog).toBeVisible();
      await expect(
        refreshedDialog.getByText("已关闭", { exact: true }),
      ).toBeVisible();
      await expect(
        refreshedDialog.getByRole("button", { name: "撤回", exact: true }),
      ).toHaveCount(0);
      await refreshedDialog
        .locator("aside nav")
        .getByRole("button", { name: /^历次稿件/ })
        .click();
      await expect(
        refreshedDialog.getByText("已撤回", { exact: true }),
      ).toBeVisible();
      await refreshedDialog
        .locator("aside nav")
        .getByRole("button", { name: /^活动记录/ })
        .click();
      await expect(
        refreshedDialog.getByText("作者撤回投稿", { exact: true }),
      ).toHaveCount(1);
      assertLifecycleStable();
    });

    await test.step("author, admin, workspace, timeline, and SQLite converge exactly once", async () => {
      if (reviewerPage === null || committedWithdraw === null) {
        throw new Error("reviewer and committed withdraw must exist");
      }
      const committedClosedAt = requireValue<string>(
        committedWithdraw.closed_at,
        "committed submission closed_at",
      );
      const committedCase = requireValue<ReviewCase>(
        committedWithdraw.current_review_case ?? null,
        "committed review case",
      );
      const committedCaseClosedAt = requireValue<string>(
        committedCase.closed_at ?? null,
        "committed review case closed_at",
      );
      const authorDetail = await apiJson<Submission>(
        page,
        "GET",
        `/review/submissions/${submissionId}`,
      );
      const adminDetail = await apiJson<Submission>(
        reviewerPage,
        "GET",
        `/admin/review/submissions/${submissionId}`,
      );
      for (const detail of [authorDetail, adminDetail]) {
        expect(detail).toMatchObject({
          id: submissionId,
          status: "closed",
          decision: "canceled",
          plugin_id: null,
          current_snapshot_id: snapshotId,
          current_review_case_id: caseId,
          current_review_case: {
            id: caseId,
            snapshot_id: snapshotId,
            status: "closed",
            decision: "canceled",
            decision_summary: withdrawNote,
            closed_by: authorDetail.author_id,
            closed_at: committedCaseClosedAt,
          },
          closed_at: committedClosedAt,
        });
        expect(detail.review_cases).toEqual([
          expect.objectContaining({
            id: caseId,
            snapshot_id: snapshotId,
            status: "closed",
            decision: "canceled",
            decision_summary: withdrawNote,
            closed_by: authorDetail.author_id,
            closed_at: committedCaseClosedAt,
          }),
        ]);
        expect(detail.events?.map((event) => event.event_type)).toEqual([
          "draft_created",
          "submitted",
          "review_started",
          "withdrawn",
        ]);
        const withdrawn = detail.events?.filter(
          (event) => event.event_type === "withdrawn",
        );
        expect(withdrawn).toEqual([
          expect.objectContaining({
            case_id: caseId,
            payload: { note: withdrawNote },
          }),
        ]);
      }
      expect(adminDetail).toEqual(authorDetail);

      const workspace = await apiJson<Workspace>(
        page,
        "GET",
        `/review/submissions/${submissionId}/workspace`,
      );
      expect(workspace.submission).toMatchObject({
        status: "closed",
        decision: "canceled",
        current_snapshot_id: snapshotId,
        current_review_case_id: caseId,
      });
      expect(workspace.overview).toMatchObject({
        current_revision: 1,
        next_actor: "none",
        action_count: 0,
      });
      expect(workspace.revisions).toEqual([
        expect.objectContaining({
          review_status: "closed",
          decision: "canceled",
          snapshot: expect.objectContaining({ id: snapshotId }),
        }),
      ]);

      const authorTimeline = await apiJson<TimelineItem[]>(
        page,
        "GET",
        `/review/submissions/${submissionId}/timeline`,
      );
      const adminTimeline = await apiJson<TimelineItem[]>(
        reviewerPage,
        "GET",
        `/admin/review/submissions/${submissionId}/timeline`,
      );
      expect(adminTimeline).toEqual(authorTimeline);
      const withdrawnTimeline = authorTimeline.filter(
        (item) => item.kind === "withdrawn",
      );
      expect(withdrawnTimeline).toEqual([
        expect.objectContaining({
          case_id: caseId,
          actor_role: "author",
          metadata: { note: withdrawNote },
        }),
      ]);
      const withdrawnEventId = withdrawnTimeline[0]?.source_id;
      expect(withdrawnEventId).toBeTruthy();
      const workspaceWithdrawn = workspace.activity.groups
        .flatMap((group) => group.items)
        .filter((item) => item.kind === "withdrawn");
      expect(workspaceWithdrawn).toEqual([
        expect.objectContaining({
          source_id: withdrawnEventId,
          case_id: caseId,
          metadata: { note: withdrawNote },
        }),
      ]);

      const notifications = await apiJson<Notification[]>(
        page,
        "GET",
        "/notifications?limit=100",
      );
      const relevantNotifications = notifications.filter(
        (item) =>
          item.target_url === `/my/plugins?submission=${submissionId}&section=overview` &&
          item.title === "插件申请已开始审核",
      );
      expect(relevantNotifications).toEqual([
        expect.objectContaining({
          id: notificationId,
          type: "review_handoff",
          content: "审核员已接手你的插件申请，可在申请详情中查看进度。",
          is_read: false,
          read_at: null,
          dismissed_at: null,
        }),
      ]);

      const audit = readPersistedAudit(submissionId, pluginSlug);
      const expectedEventIdentity = audit.events.map((event) => ({
        kind: event.event_type.toLowerCase(),
        source_id: event.id,
      }));
      expect(expectedEventIdentity).toHaveLength(4);
      expect(authorTimeline.map(({ kind, source_id }) => ({ kind, source_id }))).toEqual(
        expectedEventIdentity,
      );
      expect(
        authorDetail.events?.map((event) => ({
          kind: event.event_type,
          source_id: event.id,
        })),
      ).toEqual(expectedEventIdentity);
      const workspaceItems = workspace.activity.groups.flatMap(
        (group) => group.items,
      );
      expect(workspace.activity.raw_count).toBe(4);
      expect(workspace.activity.total_raw_count).toBe(4);
      expect(workspaceItems).toHaveLength(4);
      expect(
        workspaceItems.map(({ kind, source_id }) => ({ kind, source_id })),
      ).toEqual([...expectedEventIdentity].reverse());
      expect(audit.integrity).toBe("ok");
      expect(audit.foreignKeyViolations).toEqual([]);
      expect(
        audit.submission.map((item) => ({
          ...item,
          status: item.status.toLowerCase(),
          decision: item.decision?.toLowerCase() ?? null,
          closed_at: normalizedUtc(item.closed_at),
        })),
      ).toEqual([
        {
          id: submissionId,
          status: "closed",
          decision: "canceled",
          plugin_id: null,
          current_snapshot_id: snapshotId,
          current_review_case_id: caseId,
          closed_at: normalizedUtc(committedClosedAt),
        },
      ]);
      expect(audit.snapshots).toEqual([
        {
          id: snapshotId,
          revision_number: 1,
          resolved_commit: repositoryCommit,
          plugin_slug: pluginSlug,
        },
      ]);
      expect(
        audit.reviewCases.map((item) => ({
          ...item,
          status: item.status.toLowerCase(),
          decision: item.decision?.toLowerCase() ?? null,
          closed_at: normalizedUtc(item.closed_at),
        })),
      ).toEqual([
        {
          id: caseId,
          snapshot_id: snapshotId,
          status: "closed",
          decision: "canceled",
          decision_summary: withdrawNote,
          closed_by: authorDetail.author_id,
          closed_at: normalizedUtc(committedCaseClosedAt),
        },
      ]);
      expect(
        audit.events.map((item) => ({
          ...item,
          event_type: item.event_type.toLowerCase(),
        })),
      ).toEqual([
        expect.objectContaining({
          event_type: "draft_created",
          case_id: null,
          note: null,
          snapshot_id: snapshotId,
          review_job_id: null,
        }),
        expect.objectContaining({
          event_type: "submitted",
          case_id: null,
          note: submitNote,
          snapshot_id: snapshotId,
          review_job_id: null,
        }),
        expect.objectContaining({
          event_type: "review_started",
          case_id: caseId,
          note: startNote,
          snapshot_id: snapshotId,
          review_job_id: null,
        }),
        expect.objectContaining({
          event_type: "withdrawn",
          case_id: caseId,
          note: withdrawNote,
          snapshot_id: null,
          review_job_id: null,
        }),
      ]);
      expect(new Set(audit.events.map((event) => event.id)).size).toBe(4);
      expect(audit.reviewJobs).toEqual([]);
      expect(audit.plugins).toEqual([]);
      expect(audit.notifications).toEqual([
        {
          id: notificationId,
          type: "review_handoff",
          title: "插件申请已开始审核",
          content: "审核员已接手你的插件申请，可在申请详情中查看进度。",
          target_url: `/my/plugins?submission=${submissionId}&section=overview`,
          dedupe_key: `review:${submissionId}:case:${caseId}:started`,
          is_read: 0,
          read_at: null,
          dismissed_at: null,
        },
      ]);
      assertLifecycleStable();
    });

    if (notificationId !== null) {
      dismissedNotification = await apiJson<Notification>(
        page,
        "POST",
        `/notifications/${notificationId}/dismiss`,
      );
      expect(dismissedNotification).toMatchObject({
        id: notificationId,
        is_read: true,
        read_at: expect.any(String),
        dismissed_at: expect.any(String),
      });
    }
    const dismissedAudit = readPersistedAudit(submissionId, pluginSlug);
    expect(dismissedAudit.notifications).toEqual([
      expect.objectContaining({
        id: notificationId,
        is_read: 1,
        read_at: expect.any(String),
        dismissed_at: expect.any(String),
      }),
    ]);
    expect(normalizedUtc(dismissedAudit.notifications[0].read_at as string)).toBe(
      normalizedUtc(dismissedNotification?.read_at as string),
    );
    expect(
      normalizedUtc(dismissedAudit.notifications[0].dismissed_at as string),
    ).toBe(normalizedUtc(dismissedNotification?.dismissed_at as string));
    expect(dismissedAudit.reviewJobs).toEqual([]);
    expect(dismissedAudit.plugins).toEqual([]);
    expect(dismissedAudit.integrity).toBe("ok");
    expect(dismissedAudit.foreignKeyViolations).toEqual([]);
    assertLifecycleStable();
  } catch (error) {
    primaryError = error;
  } finally {
    await captureCleanup("verify request lifecycle before cleanup", async () => {
      if (quietAfterLoss !== null) assertLifecycleStable();
    });
    await captureCleanup("remove and await page routes", async () => {
      if (routeInstalled) await page.unrouteAll({ behavior: "wait" });
    });
    if (listenersAttached) {
      page.off("request", onRequest);
      page.off("response", onResponse);
      page.off("requestfinished", onRequestFinished);
      page.off("requestfailed", onRequestFailed);
    }
    await captureCleanup("close reviewer browser context", async () => {
      if (reviewerContext !== null) await reviewerContext.close();
    });

    const cleanupDraft = retainNullable<Submission>(draft);
    const cleanupToken = retainNullable<string>(authorToken);
    const cleanupCommittedWithdraw = retainNullable<Submission>(committedWithdraw);
    if (
      cleanupDraft !== null &&
      cleanupToken !== null &&
      cleanupCommittedWithdraw === null
    ) {
      const cleanupSubmissionId = cleanupDraft.id;
      await captureCleanup("withdraw leftover submission", async () => {
        const response = await page.context().request.post(
          `${API_BASE_URL}/review/submissions/${cleanupSubmissionId}/withdraw`,
          {
            headers: { authorization: `Bearer ${cleanupToken}` },
            data: {
              note: "Cleanup after withdraw response-loss E2E.",
            },
            timeout: CLEANUP_REQUEST_TIMEOUT_MS,
          },
        );
        const body = await response.text();
        if (response.status() === 200) return;
        if (response.status() !== 400) {
          throw new Error(`withdraw returned ${response.status()}: ${body}`);
        }
        const detailResponse = await page.context().request.get(
          `${API_BASE_URL}/review/submissions/${cleanupSubmissionId}`,
          {
            headers: { authorization: `Bearer ${cleanupToken}` },
            timeout: CLEANUP_REQUEST_TIMEOUT_MS,
          },
        );
        const detailBody = await detailResponse.text();
        if (detailResponse.status() !== 200) {
          throw new Error(
            `withdraw returned 400 and detail returned ${detailResponse.status()}: ${detailBody}`,
          );
        }
        const detail = JSON.parse(detailBody) as Submission;
        if (detail.status !== "closed") {
          throw new Error(
            `withdraw returned 400 but submission remained ${detail.status}: ${body}`,
          );
        }
      });
    }

    if (cleanupDraft !== null && cleanupToken !== null) {
      const cleanupSubmissionId = cleanupDraft.id;
      let cleanupNotifications: Notification[] = [];
      await captureCleanup("list leftover notifications", async () => {
        const response = await page.context().request.get(
          `${API_BASE_URL}/notifications?limit=100`,
          {
            headers: { authorization: `Bearer ${cleanupToken}` },
            timeout: CLEANUP_REQUEST_TIMEOUT_MS,
          },
        );
        const body = await response.text();
        if (response.status() !== 200) {
          throw new Error(`notification list returned ${response.status()}: ${body}`);
        }
        cleanupNotifications = (JSON.parse(body) as Notification[]).filter(
          (item) =>
            item.target_url ===
              `/my/plugins?submission=${cleanupSubmissionId}&section=overview` &&
            item.dismissed_at === null,
        );
      });
      for (const notification of cleanupNotifications) {
        await captureCleanup(`dismiss notification ${notification.id}`, async () => {
          const response = await page.context().request.post(
            `${API_BASE_URL}/notifications/${notification.id}/dismiss`,
            {
              headers: { authorization: `Bearer ${cleanupToken}` },
              timeout: CLEANUP_REQUEST_TIMEOUT_MS,
            },
          );
          const body = await response.text();
          if (response.status() !== 200) {
            throw new Error(`dismiss returned ${response.status()}: ${body}`);
          }
        });
      }
    }

  }
  if (cleanupErrors.length > 0) {
    throw new AggregateError(
      primaryError === null ? cleanupErrors : [primaryError, ...cleanupErrors],
      primaryError === null
        ? "cleanup failed after the E2E assertions succeeded"
        : "the E2E assertions and cleanup both failed",
    );
  }
  if (primaryError !== null) throw primaryError;
});
