import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  expect,
  type APIRequestContext,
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

type Snapshot = {
  id: number;
  revision_number: number;
  repo_url: string;
  resolved_commit: string | null;
  plugin_name: string;
  plugin_slug: string;
  description?: string | null;
};

type ReviewCase = {
  id: number;
  snapshot_id: number;
  status: "open" | "closed";
  decision: "approved" | "rejected" | "canceled" | "superseded" | null;
  decision_summary?: string | null;
};

type ReviewEvent = {
  id: number;
  event_type: string;
  case_id: number | null;
  payload: Record<string, unknown>;
};

type Submission = {
  id: number;
  status: "draft" | "submitted" | "in_review" | "closed";
  decision: "approved" | "rejected" | "canceled" | "superseded" | null;
  plugin_id: number | null;
  current_snapshot_id: number | null;
  current_review_case_id: number | null;
  current_snapshot: Snapshot | null;
  current_review_case?: ReviewCase | null;
  snapshots?: Snapshot[];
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
    snapshot: Snapshot;
    review_status: "open" | "closed" | null;
    decision: "approved" | "rejected" | "canceled" | "superseded" | null;
    decision_summary: string | null;
  }>;
  activity: {
    raw_count: number;
    total_raw_count: number;
    has_more: boolean;
    next_cursor: string | null;
    groups: Array<{
      id: string;
      kind: string;
      raw_count: number;
      items: TimelineItem[];
    }>;
  };
};

type TimelineItem = {
  id: string;
  kind: string;
  occurred_at: string;
  source_id: number;
  submission_id: number;
  snapshot_id: number | null;
  case_id: number | null;
  actor_role: string;
  actor_id: number | null;
  next_actor: string | null;
  check_id: string | null;
  outcome: string | null;
  finding_count: number | null;
  detail: string | null;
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

type RejectLedgerEntry = {
  method: string;
  pathname: string;
  body: unknown;
  responseStatuses: number[];
  terminal: "pending" | "finished" | "failed";
  failureText: string | null;
};

type RejectRouteResult =
  | { ok: true; submission: Submission }
  | { ok: false; status: number; body: string };

type Audit = {
  submission: Array<{
    id: number;
    status: string;
    decision: string | null;
    plugin_id: number | null;
    current_snapshot_id: number;
    current_review_case_id: number | null;
  }>;
  snapshots: Array<{
    id: number;
    revision_number: number;
    resolved_commit: string;
    plugin_slug: string;
  }>;
  cases: Array<{
    id: number;
    snapshot_id: number;
    status: string;
    decision: string | null;
    decision_summary: string | null;
  }>;
  events: Array<{
    id: number;
    event_type: string;
    case_id: number | null;
    note: string | null;
    summary: string | null;
    snapshot_id: number | null;
    revision_number: number | null;
    previous_case_id: number | null;
    review_job_id: number | null;
  }>;
  jobs: Array<{ id: number; snapshot_id: number; status: string }>;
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
  openSubmissionCount: number;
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
const submitNote = "Submit before reject response-loss verification.";
const marketRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "..",
);
const databasePath =
  process.env.E2E_MARKET_DATABASE_PATH ??
  path.join(marketRoot, "plugin_market.db");


class ClosedCaseActionsVisible extends Error {
  constructor() {
    super(
      "GitHub #74: the refreshed closed/rejected case still exposes approve and reject actions",
    );
    this.name = "ClosedCaseActionsVisible";
  }
}

function requireValue<T>(value: T | null | undefined, label: string): T {
  if (value === null || value === undefined) {
    throw new Error(`${label} is required`);
  }
  return value;
}

function retainNullable<T>(value: T | null): T | null {
  return value;
}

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
          data: { note: submitNote },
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
      description: `submit attempt ${attempt} hit transient GitHub resolution failure`,
    });
    if (attempt < 3) {
      await new Promise((resolve) => setTimeout(resolve, attempt * 500));
    }
  }
  expect(lastStatus, `submit response: ${lastBody}`).toBe(200);
  throw new Error("unreachable");
}

async function requestJson<T>(
  request: APIRequestContext,
  token: string,
  method: "GET" | "POST",
  pathname: string,
  data?: Record<string, unknown>,
  expectedStatus = 200,
) {
  const response = await request.fetch(`${API_BASE_URL}${pathname}`, {
    method,
    headers: { authorization: `Bearer ${token}` },
    data,
  });
  const body = await response.text();
  expect(response.status(), `${method} ${pathname}: ${body}`).toBe(
    expectedStatus,
  );
  return JSON.parse(body) as T;
}

function readAudit(submissionId: number): Audit {
  const database = new DatabaseSync(databasePath, { readOnly: true });
  try {
    const submission = database
      .prepare(
        `SELECT id, status, decision, plugin_id, current_snapshot_id,
                current_review_case_id
         FROM plugin_submissions WHERE id = ?`,
      )
      .all(submissionId) as Audit["submission"];
    const snapshots = database
      .prepare(
        `SELECT id, revision_number, resolved_commit, plugin_slug
         FROM plugin_submission_snapshots
         WHERE submission_id = ? ORDER BY revision_number`,
      )
      .all(submissionId) as Audit["snapshots"];
    const cases = database
      .prepare(
        `SELECT id, snapshot_id, status, decision, decision_summary
         FROM plugin_review_cases WHERE submission_id = ? ORDER BY id`,
      )
      .all(submissionId) as Audit["cases"];
    const events = database
      .prepare(
        `SELECT id, event_type, case_id,
                json_extract(payload, '$.note') AS note,
                json_extract(payload, '$.summary') AS summary,
                json_extract(payload, '$.snapshot_id') AS snapshot_id,
                json_extract(payload, '$.revision_number') AS revision_number,
                json_extract(payload, '$.previous_case_id') AS previous_case_id,
                json_extract(payload, '$.review_job_id') AS review_job_id
         FROM plugin_review_events WHERE submission_id = ? ORDER BY id`,
      )
      .all(submissionId) as Audit["events"];
    const jobs = database
      .prepare(
        `SELECT job.id, job.snapshot_id, job.status
         FROM plugin_review_jobs AS job
         JOIN plugin_submission_snapshots AS snapshot ON snapshot.id = job.snapshot_id
         WHERE snapshot.submission_id = ? ORDER BY job.id`,
      )
      .all(submissionId) as Audit["jobs"];
    const plugins = database
      .prepare(
        `SELECT id, slug, repo_url FROM plugins
         WHERE slug = ? OR repo_url = ? ORDER BY id`,
      )
      .all(pluginSlug, repositoryUrl) as Audit["plugins"];
    const notifications = database
      .prepare(
        `SELECT notification.id, notification.type, notification.title,
                notification.content, notification.target_url,
                notification.dedupe_key, notification.is_read,
                notification.read_at, notification.dismissed_at
         FROM notifications AS notification
         JOIN plugin_submissions AS submission
           ON submission.author_id = notification.user_id
         WHERE submission.id = ? AND notification.dedupe_key LIKE ?
         ORDER BY notification.id`,
      )
      .all(submissionId, `review:${submissionId}:%`) as Audit["notifications"];
    const openRow = database
      .prepare(
        `SELECT COUNT(DISTINCT submission.id) AS count
         FROM plugin_submissions AS submission
         JOIN plugin_submission_snapshots AS snapshot
           ON snapshot.submission_id = submission.id
         WHERE submission.status != 'CLOSED'
           AND (snapshot.plugin_slug = ? OR snapshot.repo_url = ?)`,
      )
      .get(pluginSlug, repositoryUrl) as { count: number };
    const integrity = database.prepare("PRAGMA integrity_check").get() as {
      integrity_check: string;
    };
    return {
      submission,
      snapshots,
      cases,
      events,
      jobs,
      plugins,
      notifications,
      openSubmissionCount: openRow.count,
      integrity: integrity.integrity_check,
      foreignKeyViolations: database.prepare("PRAGMA foreign_key_check").all(),
    };
  } finally {
    database.close();
  }
}

async function cleanupRejectedFixture(args: {
  request: APIRequestContext;
  submissionId: number;
  authorToken: string;
  snapshotId: number;
  reviewCaseId: number;
  rejectionSummary: string;
}) {
  const {
    request,
    submissionId,
    authorToken,
    snapshotId,
    reviewCaseId,
    rejectionSummary,
  } = args;
  const detail = await requestJson<Submission>(
    request,
    authorToken,
    "GET",
    `/review/submissions/${submissionId}`,
  );
  expect(detail).toMatchObject({
    id: submissionId,
    status: "closed",
    decision: "rejected",
    plugin_id: null,
    current_snapshot_id: snapshotId,
    current_review_case_id: reviewCaseId,
    current_review_case: {
      id: reviewCaseId,
      snapshot_id: snapshotId,
      status: "closed",
      decision: "rejected",
      decision_summary: rejectionSummary,
    },
  });

  const notifications = await requestJson<Notification[]>(
    request,
    authorToken,
    "GET",
    "/notifications?limit=100",
  );
  const relevant = notifications.filter(
    (item) =>
      item.target_url === `/my/plugins?submission=${submissionId}&section=overview` &&
      item.dismissed_at === null,
  );
  for (const notification of relevant) {
    await requestJson(
      request,
      authorToken,
      "POST",
      `/notifications/${notification.id}/dismiss`,
    );
  }
  const finalAudit = readAudit(submissionId);
  expect(finalAudit.submission).toHaveLength(1);
  expect(finalAudit.submission[0]?.status.toLowerCase()).toBe("closed");
  expect(finalAudit.submission[0]?.decision?.toLowerCase()).toBe("rejected");
  expect(finalAudit.submission[0]?.plugin_id).toBeNull();
  expect(finalAudit.submission[0]?.current_snapshot_id).toBe(snapshotId);
  expect(finalAudit.submission[0]?.current_review_case_id).toBe(reviewCaseId);
  expect(finalAudit.snapshots).toHaveLength(1);
  expect(finalAudit.cases).toHaveLength(1);
  expect(finalAudit.cases[0]).toMatchObject({
    id: reviewCaseId,
    snapshot_id: snapshotId,
    decision_summary: rejectionSummary,
  });
  expect(finalAudit.cases[0]?.status.toLowerCase()).toBe("closed");
  expect(finalAudit.cases[0]?.decision?.toLowerCase()).toBe("rejected");
  expect(finalAudit.events).toHaveLength(4);
  expect(finalAudit.events.map((item) => item.event_type.toLowerCase())).toEqual([
    "draft_created",
    "submitted",
    "review_started",
    "rejected",
  ]);
  expect(finalAudit.openSubmissionCount).toBe(0);
  expect(finalAudit.plugins).toEqual([]);
  expect(finalAudit.jobs).toEqual([]);
  expect(finalAudit.notifications).toHaveLength(2);
  expect(
    finalAudit.notifications.map((item) => ({
      title: item.title,
      dedupe_key: item.dedupe_key,
    })),
  ).toEqual([
    {
      title: "插件申请已开始审核",
      dedupe_key: `review:${submissionId}:case:${reviewCaseId}:started`,
    },
    {
      title: "插件申请未通过",
      dedupe_key: `review:${submissionId}:case:${reviewCaseId}:rejected`,
    },
  ]);
  expect(
    finalAudit.notifications.every(
      (item) =>
        item.is_read === 1 &&
        item.read_at !== null &&
        item.dismissed_at !== null,
    ),
  ).toBe(true);
  expect(finalAudit.integrity).toBe("ok");
  expect(finalAudit.foreignKeyViolations).toEqual([]);
}

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("a lost reviewer-reject response converges after explicit admin refresh", async ({
  browser,
  page,
}) => {
  test.setTimeout(180_000);
  const unique = `${Date.now().toString(36)}-${randomUUID().slice(0, 8)}`;
  const pluginName = `Reject response recovery ${unique}`;
  const rejectionSummary = `Reject exactly once after response loss ${unique}.`;
  const startNote = `Open the review case before lost reject ${unique}.`;
  const expectedPayload = { summary: rejectionSummary };
  let draft: Submission | null = null;
  let reviewerContext: BrowserContext | null = null;
  let reviewerPage: Page | null = null;
  let authorToken: string | null = null;
  let caseId: number | null = null;
  let rejectPath: string | null = null;
  let routeInstalled = false;
  let listenersAttached = false;
  let cleanupVerified = false;
  let closedCaseActionsVisible = false;
  let cleanupError: Error | null = null;
  let interceptedCount = 0;
  let quietAfterLoss: string | null = null;
  const ledger: RejectLedgerEntry[] = [];
  const byRequest = new Map<Request, RejectLedgerEntry>();
  const pending = new Set<Request>();
  const isRejectPost = (browserRequest: Request) =>
    rejectPath !== null &&
    browserRequest.method() === "POST" &&
    new URL(browserRequest.url()).pathname === rejectPath;
  const onRequest = (browserRequest: Request) => {
    if (!isRejectPost(browserRequest)) return;
    const entry: RejectLedgerEntry = {
      method: browserRequest.method(),
      pathname: new URL(browserRequest.url()).pathname,
      body: browserRequest.postDataJSON(),
      responseStatuses: [],
      terminal: "pending",
      failureText: null,
    };
    ledger.push(entry);
    byRequest.set(browserRequest, entry);
    pending.add(browserRequest);
  };
  const onResponse = (browserResponse: Response) => {
    const entry = byRequest.get(browserResponse.request());
    if (entry) entry.responseStatuses.push(browserResponse.status());
  };
  const settle = (browserRequest: Request, failed: boolean) => {
    const entry = byRequest.get(browserRequest);
    if (!entry || entry.terminal !== "pending") return;
    entry.terminal = failed ? "failed" : "finished";
    entry.failureText = failed
      ? (browserRequest.failure()?.errorText ?? "unknown request failure")
      : null;
    pending.delete(browserRequest);
  };
  const onFinished = (browserRequest: Request) => settle(browserRequest, false);
  const onFailed = (browserRequest: Request) => settle(browserRequest, true);
  const ledgerSnapshot = () =>
    JSON.stringify({ interceptedCount, pending: pending.size, ledger });
  const assertLifecycleStable = () => {
    expect(interceptedCount).toBe(1);
    expect(pending.size).toBe(0);
    expect(ledger).toHaveLength(1);
    if (quietAfterLoss !== null) expect(ledgerSnapshot()).toBe(quietAfterLoss);
  };

  try {
    await test.step("create one isolated in-review submission", async () => {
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
          description: `Reject response-loss fixture ${unique}.`,
          short_description: "Reviewer reject response-loss E2E.",
          zone_slug: "function",
          tags: ["E2E"],
          submitted_ref: repositoryCommit,
          resolved_commit: repositoryCommit,
          commit_url: `${repositoryUrl}/commit/${repositoryCommit}`,
          license_name: "MIT",
          metadata: { source: "reject_response_recovery_e2e" },
        },
        201,
      );
      const submitted = await submitWithBoundedGithubRetry(page, draft.id);
      expect(submitted).toMatchObject({
        status: "submitted",
        decision: null,
        plugin_id: null,
      });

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
      caseId = started.current_review_case_id;
      expect(caseId).toBeTruthy();
      expect(started).toMatchObject({
        status: "in_review",
        decision: null,
        plugin_id: null,
        current_snapshot_id: submitted.current_snapshot_id,
        current_review_case: {
          id: caseId,
          status: "open",
          decision: null,
        },
      });
    });

    const createdDraft = requireValue<Submission>(draft, "created draft");
    const reviewPage = requireValue<Page>(reviewerPage, "reviewer page");
    const submissionId = createdDraft.id;
    const snapshotId = requireValue<number>(
      createdDraft.current_snapshot_id,
      "current snapshot id",
    );
    const reviewCaseId = requireValue<number>(caseId, "review case id");
    rejectPath = `/api/v1/admin/review/cases/${reviewCaseId}/reject`;
    const routePattern = `**${rejectPath}`;

    await test.step("commit one real reject and lose only its browser response", async () => {
      await reviewPage.goto(
        `/#/admin/review/workspace?submission=${submissionId}`,
      );
      await expect(
        reviewPage.getByRole("heading", { name: "审核工作区" }),
      ).toBeVisible();
      await expect(
        reviewPage.getByRole("heading", { name: pluginName }),
      ).toBeVisible();
      const rejectButton = reviewPage.getByRole("button", {
        name: "驳回",
        exact: true,
      });
      await expect(rejectButton).toBeEnabled();
      await reviewPage
        .getByPlaceholder("审核结论摘要…")
        .fill(rejectionSummary);

      reviewPage.on("request", onRequest);
      reviewPage.on("response", onResponse);
      reviewPage.on("requestfinished", onFinished);
      reviewPage.on("requestfailed", onFailed);
      listenersAttached = true;

      let resolveRoute!: (result: RejectRouteResult) => void;
      let rejectRoute!: (error: unknown) => void;
      const routeResult = new Promise<RejectRouteResult>((resolve, reject) => {
        resolveRoute = resolve;
        rejectRoute = reject;
      });
      await reviewPage.route(routePattern, async (route) => {
        if (!isRejectPost(route.request())) {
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

      await rejectButton.click();
      const result = await routeResult;
      if (!result.ok) {
        throw new Error(
          `real reject returned ${result.status}: ${result.body}`,
        );
      }
      expect(result.submission).toMatchObject({
        id: submissionId,
        status: "closed",
        decision: "rejected",
        plugin_id: null,
        current_snapshot_id: snapshotId,
        current_review_case_id: reviewCaseId,
        current_review_case: {
          id: reviewCaseId,
          snapshot_id: snapshotId,
          status: "closed",
          decision: "rejected",
          decision_summary: rejectionSummary,
        },
      });
      await expect.poll(() => ledger[0]?.terminal).toBe("failed");
      await expect(
        reviewPage.getByText("审核操作没有成功，请检查权限或后端日志。"),
      ).toBeVisible();
      await expect(rejectButton).toBeEnabled();
      await expect.poll(() => pending.size).toBe(0);
      expect(ledger).toEqual([
        expect.objectContaining({
          method: "POST",
          pathname: rejectPath,
          body: expectedPayload,
          responseStatuses: [],
          terminal: "failed",
          failureText: expect.stringMatching(/ERR_CONNECTION_RESET|ERR_FAILED/),
        }),
      ]);
      quietAfterLoss = ledgerSnapshot();
      await new Promise((resolve) => setTimeout(resolve, 750));
      assertLifecycleStable();

      const detailResponse = reviewPage.waitForResponse(
        (response) =>
          response.request().method() === "GET" &&
          new URL(response.url()).pathname ===
            `/api/v1/admin/review/submissions/${submissionId}`,
      );
      await reviewPage.getByRole("button", { name: "同步" }).click();
      expect((await detailResponse).status()).toBe(200);
      await expect(
        reviewPage.getByText("已关闭", { exact: true }).first(),
      ).toBeVisible();
      await expect(
        reviewPage.getByText("插件申请未通过", { exact: true }),
      ).toBeVisible();
      await reviewPage.reload();
      await expect(
        reviewPage.getByRole("heading", { name: pluginName }),
      ).toBeVisible();
      await expect(
        reviewPage.getByText("已关闭", { exact: true }).first(),
      ).toBeVisible();
      await expect(
        reviewPage.getByText("插件申请未通过", { exact: true }),
      ).toBeVisible();
      const refreshedApprove = reviewPage.getByRole("button", {
        name: "通过",
        exact: true,
      });
      const refreshedReject = reviewPage.getByRole("button", {
        name: "驳回",
        exact: true,
      });
      const approveCount = await refreshedApprove.count();
      const rejectCount = await refreshedReject.count();
      if (approveCount === 1 && rejectCount === 1) {
        await expect(refreshedApprove).toBeVisible();
        await expect(refreshedReject).toBeVisible();
        closedCaseActionsVisible = true;
      } else {
        expect(approveCount).toBe(0);
        expect(rejectCount).toBe(0);
      }
      assertLifecycleStable();
    });

    await test.step("all public projections and SQLite converge to one rejection", async () => {
      const authorDetail = await apiJson<Submission>(
        page,
        "GET",
        `/review/submissions/${submissionId}`,
      );
      const adminDetail = await apiJson<Submission>(
        reviewPage,
        "GET",
        `/admin/review/submissions/${submissionId}`,
      );
      for (const detail of [authorDetail, adminDetail]) {
        expect(detail).toMatchObject({
          id: submissionId,
          status: "closed",
          decision: "rejected",
          plugin_id: null,
          current_snapshot_id: snapshotId,
          current_review_case_id: reviewCaseId,
          current_review_case: {
            id: reviewCaseId,
            snapshot_id: snapshotId,
            status: "closed",
            decision: "rejected",
            decision_summary: rejectionSummary,
          },
        });
        expect(detail.review_cases).toEqual([
          expect.objectContaining({
            id: reviewCaseId,
            status: "closed",
            decision: "rejected",
            decision_summary: rejectionSummary,
          }),
        ]);
        expect(detail.events?.map((event) => event.event_type)).toEqual([
          "draft_created",
          "submitted",
          "review_started",
          "rejected",
        ]);
        expect(
          detail.events?.filter((event) => event.event_type === "rejected"),
        ).toEqual([
          expect.objectContaining({
            case_id: reviewCaseId,
            payload: { summary: rejectionSummary },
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
        decision: "rejected",
        current_review_case_id: reviewCaseId,
      });
      expect(workspace.overview).toMatchObject({
        current_revision: 1,
        next_actor: "none",
        action_count: 0,
      });
      expect(workspace.revisions).toEqual([
        expect.objectContaining({
          review_status: "closed",
          decision: "rejected",
          decision_summary: rejectionSummary,
          snapshot: expect.objectContaining({ id: snapshotId }),
        }),
      ]);

      const audit = readAudit(submissionId);
      expect(
        audit.events.map((event) => event.event_type.toLowerCase()),
      ).toEqual([
        "draft_created",
        "submitted",
        "review_started",
        "rejected",
      ]);
      const draftEvent = requireValue(audit.events[0], "draft-created event");
      const submittedEvent = requireValue(audit.events[1], "submitted event");
      const startedEvent = requireValue(audit.events[2], "review-started event");
      const rejectedEvent = requireValue(audit.events[3], "rejected event");
      const expectedTimelineIdentity = [
        {
          id: `event:${draftEvent.id}`,
          kind: "draft_created",
          source_id: draftEvent.id,
          submission_id: submissionId,
          snapshot_id: snapshotId,
          case_id: null,
        },
        {
          id: `event:${submittedEvent.id}`,
          kind: "submitted",
          source_id: submittedEvent.id,
          submission_id: submissionId,
          snapshot_id: snapshotId,
          case_id: null,
        },
        {
          id: `event:${startedEvent.id}`,
          kind: "review_started",
          source_id: startedEvent.id,
          submission_id: submissionId,
          snapshot_id: snapshotId,
          case_id: reviewCaseId,
        },
        {
          id: `event:${rejectedEvent.id}`,
          kind: "rejected",
          source_id: rejectedEvent.id,
          submission_id: submissionId,
          snapshot_id: null,
          case_id: reviewCaseId,
        },
      ];
      const timelineIdentity = (item: TimelineItem) => ({
        id: item.id,
        kind: item.kind,
        source_id: item.source_id,
        submission_id: item.submission_id,
        snapshot_id: item.snapshot_id,
        case_id: item.case_id,
      });

      const authorTimeline = await apiJson<TimelineItem[]>(
        page,
        "GET",
        `/review/submissions/${submissionId}/timeline`,
      );
      const adminTimeline = await apiJson<TimelineItem[]>(
        reviewPage,
        "GET",
        `/admin/review/submissions/${submissionId}/timeline`,
      );
      expect(authorTimeline.map(timelineIdentity)).toEqual(
        expectedTimelineIdentity,
      );
      expect(adminTimeline.map(timelineIdentity)).toEqual(
        expectedTimelineIdentity,
      );
      expect(adminTimeline).toEqual(authorTimeline);
      const rejectedTimeline = authorTimeline.filter(
        (item) => item.kind === "rejected",
      );
      expect(rejectedTimeline).toEqual([
        expect.objectContaining({
          case_id: reviewCaseId,
          actor_role: "reviewer",
          metadata: { summary: rejectionSummary },
        }),
      ]);
      const rejectedEventId = rejectedEvent.id;
      expect(workspace.activity).toMatchObject({
        raw_count: 4,
        total_raw_count: 4,
        has_more: false,
        next_cursor: null,
      });
      expect(workspace.activity.groups).toHaveLength(4);
      expect(
        workspace.activity.groups.every(
          (group) => group.raw_count === 1 && group.items.length === 1,
        ),
      ).toBe(true);
      const workspaceItems = workspace.activity.groups.flatMap(
        (group) => group.items,
      );
      expect(workspaceItems.map(timelineIdentity)).toEqual(
        [...expectedTimelineIdentity].reverse(),
      );
      const sharedTimelineFields = [
        "id",
        "kind",
        "occurred_at",
        "source_id",
        "submission_id",
        "snapshot_id",
        "case_id",
        "actor_role",
        "actor_id",
        "next_actor",
        "check_id",
        "outcome",
        "finding_count",
        "detail",
      ] as const;
      const timelineBySource = new Map(
        authorTimeline.map((item) => [item.source_id, item]),
      );
      for (const item of workspaceItems) {
        const timelineItem = timelineBySource.get(item.source_id);
        expect(timelineItem).toBeTruthy();
        expect(
          Object.fromEntries(
            sharedTimelineFields.map((field) => [field, item[field]]),
          ),
        ).toEqual(
          Object.fromEntries(
            sharedTimelineFields.map((field) => [field, timelineItem?.[field]]),
          ),
        );
        const expectedMetadata = { ...timelineItem?.metadata };
        if (timelineItem?.snapshot_id === snapshotId) {
          Object.assign(expectedMetadata, {
            revision_number: 1,
            commit_sha: repositoryCommit,
            submitted_ref: repositoryCommit,
          });
        }
        expect(item.metadata).toEqual(expectedMetadata);
      }
      expect(
        workspaceItems.filter((item) => item.kind === "rejected"),
      ).toEqual([
        expect.objectContaining({
          source_id: rejectedEventId,
          case_id: reviewCaseId,
          metadata: { summary: rejectionSummary },
        }),
      ]);

      const notifications = await apiJson<Notification[]>(
        page,
        "GET",
        "/notifications?limit=100",
      );
      const relevant = notifications.filter(
        (item) => item.target_url === `/my/plugins?submission=${submissionId}&section=overview`,
      );
      const startedDedupeKey =
        `review:${submissionId}:case:${reviewCaseId}:started`;
      const rejectedDedupeKey =
        `review:${submissionId}:case:${reviewCaseId}:rejected`;
      const startedNotification = requireValue(
        audit.notifications.find((item) => item.dedupe_key === startedDedupeKey),
        "persisted review-started notification",
      );
      const rejectedNotification = requireValue(
        audit.notifications.find(
          (item) => item.dedupe_key === rejectedDedupeKey,
        ),
        "persisted rejected notification",
      );
      expect(audit.notifications.map((item) => item.dedupe_key)).toEqual([
        startedDedupeKey,
        rejectedDedupeKey,
      ]);
      expect(startedNotification.id).toBeLessThan(rejectedNotification.id);
      expect(
        relevant.map((item) => ({
          id: item.id,
          type: item.type,
          title: item.title,
          content: item.content,
          target_url: item.target_url,
          is_read: item.is_read,
          read_at: item.read_at,
          dismissed_at: item.dismissed_at,
        })),
      ).toEqual([
        {
          id: rejectedNotification.id,
          type: "review_handoff",
          title: "插件申请未通过",
          content: "审核已结束，请查看审核结论。",
          target_url: `/my/plugins?submission=${submissionId}&section=overview`,
          is_read: false,
          read_at: null,
          dismissed_at: null,
        },
        {
          id: startedNotification.id,
          type: "review_handoff",
          title: "插件申请已开始审核",
          content: "审核员已接手你的插件申请，可在申请详情中查看进度。",
          target_url: `/my/plugins?submission=${submissionId}&section=overview`,
          is_read: false,
          read_at: null,
          dismissed_at: null,
        },
      ]);

      await page.goto(`/#/my/plugins?submission=${submissionId}`);
      const authorDialog = page.getByRole("dialog", { name: pluginName });
      await expect(authorDialog).toBeVisible();
      await expect(
        authorDialog.getByText("未通过", { exact: true }).first(),
      ).toBeVisible();
      const revisionsEntry = authorDialog
        .locator("aside nav")
        .getByRole("button", { name: /^历次稿件/ });
      await expect(revisionsEntry).toBeVisible();
      await revisionsEntry.click();
      await expect(authorDialog.getByText(rejectionSummary)).toBeVisible();

      expect(audit.integrity).toBe("ok");
      expect(audit.foreignKeyViolations).toEqual([]);
      expect(
        audit.submission.map((item) => ({
          ...item,
          status: item.status.toLowerCase(),
          decision: item.decision?.toLowerCase() ?? null,
        })),
      ).toEqual([
        {
          id: submissionId,
          status: "closed",
          decision: "rejected",
          plugin_id: null,
          current_snapshot_id: snapshotId,
          current_review_case_id: reviewCaseId,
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
        audit.cases.map((item) => ({
          ...item,
          status: item.status.toLowerCase(),
          decision: item.decision?.toLowerCase() ?? null,
        })),
      ).toEqual([
        {
          id: reviewCaseId,
          snapshot_id: snapshotId,
          status: "closed",
          decision: "rejected",
          decision_summary: rejectionSummary,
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
          snapshot_id: snapshotId,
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
          case_id: reviewCaseId,
          note: startNote,
          snapshot_id: snapshotId,
        }),
        expect.objectContaining({
          event_type: "rejected",
          case_id: reviewCaseId,
          summary: rejectionSummary,
        }),
      ]);
      expect(new Set(audit.events.map((event) => event.id)).size).toBe(4);
      expect(audit.jobs).toEqual([]);
      expect(audit.plugins).toEqual([]);
      expect(audit.openSubmissionCount).toBe(0);
      expect(audit.notifications).toEqual([
        {
          id: startedNotification.id,
          type: "review_handoff",
          title: "插件申请已开始审核",
          content: "审核员已接手你的插件申请，可在申请详情中查看进度。",
          target_url: `/my/plugins?submission=${submissionId}&section=overview`,
          dedupe_key: startedDedupeKey,
          is_read: 0,
          read_at: null,
          dismissed_at: null,
        },
        {
          id: rejectedNotification.id,
          type: "review_handoff",
          title: "插件申请未通过",
          content: "审核已结束，请查看审核结论。",
          target_url: `/my/plugins?submission=${submissionId}&section=overview`,
          dedupe_key: rejectedDedupeKey,
          is_read: 0,
          read_at: null,
          dismissed_at: null,
        },
      ]);
      assertLifecycleStable();
    });

    const cleanupAuthorToken = requireValue<string>(
      authorToken,
      "cleanup author token",
    );
    await cleanupRejectedFixture({
      request: page.context().request,
      submissionId,
      authorToken: cleanupAuthorToken,
      snapshotId,
      reviewCaseId,
      rejectionSummary,
    });
    cleanupVerified = true;
    assertLifecycleStable();
  } finally {
    const cleanupFailures: Error[] = [];
    try {
      const cleanupDraft = retainNullable<Submission>(draft);
      const cleanupToken = retainNullable<string>(authorToken);
      const cleanupCaseId = retainNullable<number>(caseId);
      if (!cleanupVerified && cleanupDraft !== null && cleanupToken !== null) {
        const cleanupSnapshotId = cleanupDraft.current_snapshot_id;
        if (cleanupSnapshotId === null || cleanupCaseId === null) {
          cleanupFailures.push(
            new Error("rejected fixture identifiers are unavailable for cleanup"),
          );
        } else {
          await cleanupRejectedFixture({
            request: page.context().request,
            submissionId: cleanupDraft.id,
            authorToken: cleanupToken,
            snapshotId: cleanupSnapshotId,
            reviewCaseId: cleanupCaseId,
            rejectionSummary,
          });
        }
      }
    } catch (error) {
      cleanupFailures.push(
        error instanceof Error ? error : new Error(String(error)),
      );
    }

    const cleanupReviewerPage = retainNullable<Page>(reviewerPage);
    const cleanupReviewerContext = retainNullable<BrowserContext>(reviewerContext);
    if (routeInstalled && cleanupReviewerPage !== null && rejectPath !== null) {
      try {
        await cleanupReviewerPage.unroute(`**${rejectPath}`);
      } catch (error) {
        cleanupFailures.push(
          error instanceof Error ? error : new Error(String(error)),
        );
      }
    }
    if (listenersAttached && cleanupReviewerPage !== null) {
      cleanupReviewerPage.off("request", onRequest);
      cleanupReviewerPage.off("response", onResponse);
      cleanupReviewerPage.off("requestfinished", onFinished);
      cleanupReviewerPage.off("requestfailed", onFailed);
    }
    if (cleanupReviewerContext !== null) {
      try {
        await cleanupReviewerContext.close();
      } catch (error) {
        cleanupFailures.push(
          error instanceof Error ? error : new Error(String(error)),
        );
      }
    }

    if (cleanupFailures.length > 0) {
      cleanupError = new AggregateError(
        cleanupFailures,
        `reject response-loss cleanup failed in ${cleanupFailures.length} place(s)`,
      );
      test.info().annotations.push({
        type: "cleanup-error",
        description: cleanupError.message,
      });
    }
  }
  if (cleanupError !== null) throw cleanupError;
  if (closedCaseActionsVisible) throw new ClosedCaseActionsVisible();
});
