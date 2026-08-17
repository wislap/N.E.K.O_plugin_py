import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  Archive,
  CheckCircle2,
  CircleDot,
  CircleUserRound,
  ExternalLink,
  GitBranch,
  MessageSquarePlus,
  Pencil,
  RefreshCw,
  Search,
  MessagesSquare,
  Timer,
  TriangleAlert,
  XCircle
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { ReviewEvidencePanel } from "@/components/admin/ReviewEvidencePanel";
import { ReviewCheckMatrixPanel } from "@/components/admin/ReviewCheckMatrixPanel";
import { ReviewApprovalGatePanel } from "@/components/admin/ReviewApprovalGatePanel";
import { ReviewFindingDiffPanel } from "@/components/review/ReviewFindingDiffPanel";
import { ReviewFindingThreadPanel } from "@/components/review/ReviewFindingThreadPanel";
import { ReviewTimeline } from "@/components/review/ReviewTimeline";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { SubmissionConversationPanel } from "@/components/conversations/SubmissionConversationPanel";
import type {
  ReviewComment,
  ReviewCommentPayload,
  ReviewCommentUpdatePayload,
  ReviewOperations,
  ReviewSubmission
} from "@/services/adminApi";
import { getErrorMessage, normalizeError, notifySuccess, reportError } from "@/lib/error-reporting";
import {
  reviewSeverityClass,
  reviewSeverityLabel,
  reviewSeverityOptions,
  type ReviewSeverity,
} from "@/lib/review-severity";
import {
  reviewTargetAreaLabel,
  reviewTargetAreaOptions,
  type ReviewTargetArea,
} from "@/lib/review-target-area";
import {
  filterReviewQueue,
  reviewQueueBucket,
  reviewQueueBucketPresentation,
  reviewProgressPresentation,
  reviewSubmissionStatusLabel,
  reviewSubmissionWaitLabel,
  type ReviewQueueFilter,
} from "@/admin/reviewWorkspacePresentation";
import { reviewTerminalPresentation } from "@/admin/reviewArchivePresentation";
import { reviewInfrastructureAlert } from "@/admin/reviewOperationsPresentation";
import { reviewPaginationPresentation } from "@/admin/reviewPaginationPresentation";
import {
  activeReviewSubmissionId,
  linkedReviewSubmissionId,
} from "@/admin/reviewWorkspaceSelection";
import {
  REVIEW_WORKSPACE_LIST_PARAMS,
  usePrefetchReviewSubmission,
  useReviewApprovalGate,
  useReviewCheckMatrix,
  useReviewEvidence,
  useReviewFindingDiff,
  useInvalidateReviewFindingThread,
  useReviewOperations,
  useReviewMutations,
  useReviewSubmission,
  useReviewSubmissions,
  useReviewTimeline
} from "@/admin/reviewQueries";

const SELECTED_SUBMISSION_STORAGE_KEY = "neko.admin.review.selectedSubmissionId";

/**
 * 意见线程 Sheet 的展开来源。`deepLink` 是初始态：还没人动过 Sheet，展开哪条由
 * URL 的 `finding` 决定；一旦审核员自己开或关过一次就转为 `manual`，此后 URL
 * 参数不再参与，手动结果不会被深链覆盖回去（R1.9）。
 */
type FindingThreadSelection =
  | { source: "deepLink" }
  | { source: "manual"; findingId: number | null };

/**
 * 解析 URL 的 `finding`。只有正整数才是可能存在的意见标识；空串、非数字、小数、
 * 0 与负数都当作没带这个参数。审核工作台的其它通知只带 `submission`，所以缺失即
 * 不展开。意见是否属于当前投稿由渲染时在当前意见列表里查得为准。
 */
function parseDeepLinkFindingId(value: string | null): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

/**
 * 意见卡片上的 `severity` / `target_area` 渲染入口（R3.4 / R3.6 / R3.8）。
 *
 * 类型上这两个字段是封闭枚举，但实际数据来自后端 JSON：后端加了新取值而前端类型
 * 还没跟上时，运行时就会拿到枚举外的字符串。这两个适配器把入参放宽成 `string`
 * 再交给共享模块（模块内部对未知 key 的查表结果为 `undefined`，于是 label 回落成
 * 取值原文、class 回落成中性灰），卡片其余内容照常渲染，不会因为一个陌生取值而
 * 整卡空白。断言不可省：共享模块的签名是窄类型，这里的放宽是有意为之。
 */
function findingSeverityLabel(severity: string): string {
  return reviewSeverityLabel(severity as ReviewSeverity);
}

function findingSeverityClass(severity: string): string {
  return reviewSeverityClass(severity as ReviewSeverity);
}

function findingTargetAreaLabel(targetArea: string): string {
  return reviewTargetAreaLabel(targetArea as ReviewTargetArea);
}

function progressToneClass(tone: ReturnType<typeof reviewProgressPresentation>["tone"]) {
  if (tone === "danger") return "border-red-500/30 bg-red-500/10";
  if (tone === "warning") return "border-orange-500/30 bg-orange-500/10";
  if (tone === "success") return "border-emerald-500/30 bg-emerald-500/10";
  if (tone === "info") return "border-blue-500/30 bg-blue-500/10";
  return "border-border bg-muted/30";
}

/** 只读归档视图的终态徽标着色，与归档页同一套色阶（R6.2）。 */
function terminalBadgeClass(tone: ReturnType<typeof reviewTerminalPresentation>["tone"]) {
  if (tone === "success") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (tone === "danger") return "border-red-500/30 bg-red-500/10 text-red-300";
  if (tone === "warning") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

/**
 * 队列名称的单一入口：左栏四个筛选按钮与「选中项不在此队列」提示条共用（R7.3），
 * 不另造一套队列名。四个取值沿用原来按钮上那四个 key，标签文字不变。
 */
function queueFilterLabel(filter: ReviewQueueFilter): string {
  if (filter === "author") return copy("admin:auto.reviewWorkspacePresentation.waitingForAuthor");
  if (filter === "system") return copy("admin:auto.reviewWorkspacePresentation.theSystemIsProcessing");
  if (filter === "all") return copy("admin:auto.reviewWorkspace.allInProgress");
  return copy("admin:auto.dashboard.pendingReview");
}

function queueBadgeClass(tone: ReturnType<typeof reviewQueueBucketPresentation>["tone"]) {
  if (tone === "warning") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  if (tone === "info") return "border-blue-500/30 bg-blue-500/10 text-blue-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

function ReviewFindingEditForm({
  comment,
  isSubmitting,
  onCancel,
  onSubmit
}: {
  comment: ReviewComment;
  isSubmitting: boolean;
  onCancel: () => void;
  onSubmit: (payload: ReviewCommentUpdatePayload) => Promise<void>;
}) {
  const [form, setForm] = useState<ReviewCommentPayload>({
    severity: comment.severity,
    target_area: comment.target_area,
    target_ref: comment.target_ref ?? "",
    body: comment.body
  });
  const [error, setError] = useState("");
  const trimmedTargetRef = (form.target_ref ?? "").trim();
  const clearsTargetRef = trimmedTargetRef === "" && Boolean(comment.target_ref);
  const canSubmit = Boolean(form.body.trim()) && !isSubmitting;

  const submit = async () => {
    if (!canSubmit) return;
    setError("");
    const payload: ReviewCommentUpdatePayload = {
      severity: form.severity,
      target_area: form.target_area,
      body: form.body.trim()
    };
    if (trimmedTargetRef) {
      payload.target_ref = trimmedTargetRef;
    }
    try {
      await onSubmit(payload);
    } catch (caught) {
      setError(getErrorMessage(caught, copy("admin:auto.reviewWorkspace.theReviewCommentWasNotUpdatedPleaseTryAgain")));
    }
  };

  return (
    <div className="space-y-2" aria-label={copy("admin:auto.reviewWorkspace.editReviewComment")}>
      <div className="grid grid-cols-2 gap-2">
        <Select
          value={form.severity}
          onValueChange={(value) => setForm((current) => ({ ...current, severity: value as ReviewComment["severity"] }))}
        >
          <SelectTrigger aria-label={copy("admin:auto.reviewWorkspace.severity")}><SelectValue /></SelectTrigger>
          <SelectContent>
            {reviewSeverityOptions().map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select
          value={form.target_area}
          onValueChange={(value) => setForm((current) => ({ ...current, target_area: value as ReviewComment["target_area"] }))}
        >
          <SelectTrigger aria-label={copy("admin:auto.reviewWorkspace.targetArea")}><SelectValue /></SelectTrigger>
          <SelectContent>
            {reviewTargetAreaOptions().map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>
      <Input
        value={form.target_ref ?? ""}
        onChange={(event) => setForm((current) => ({ ...current, target_ref: event.target.value }))}
        placeholder={copy("admin:auto.reviewWorkspace.targetFileFieldSuchAsPluginToml")}
        aria-label={copy("admin:auto.reviewWorkspace.targetFileFieldSuchAsPluginToml")}
      />
      {clearsTargetRef && (
        <p className="text-xs text-muted-foreground">
          {copy("admin:auto.reviewWorkspace.clearingTheTargetLocationWillNotRemoveTheSaved")}
        </p>
      )}
      <Textarea
        value={form.body}
        onChange={(event) => setForm((current) => ({ ...current, body: event.target.value }))}
        placeholder={copy("admin:auto.reviewWorkspace.addReviewComment")}
        aria-label={copy("admin:auto.reviewWorkspace.editReviewComment")}
        rows={4}
      />
      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={!canSubmit} onClick={() => void submit()}>
          {copy("admin:auto.reviewWorkspace.saveChanges")}
        </Button>
        <Button variant="outline" size="sm" disabled={isSubmitting} onClick={onCancel}>
          {copy("admin:auto.reviewApprovalGatePanel.cancel")}
        </Button>
      </div>
    </div>
  );
}

function ReviewInfrastructureNotice({
  operations,
  isError,
}: {
  operations?: ReviewOperations;
  isError: boolean;
}) {
  const alert = operations ? reviewInfrastructureAlert(operations) : null;
  if (!alert && !(isError && !operations)) return null;
  const tone = alert?.tone ?? "danger";
  return (
    <div className={`flex flex-wrap items-center gap-3 rounded-lg border px-4 py-3 text-sm ${
      tone === "danger"
        ? "border-red-500/30 bg-red-500/10 text-red-200"
        : "border-orange-500/30 bg-orange-500/10 text-orange-200"
    }`}>
      <TriangleAlert className="h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">
        <span className="font-medium">{alert?.title ?? copy("admin:auto.reviewWorkspace.unableToReadAuditOperationAndMaintenanceStatus")}</span>
        <span className="ml-2 text-muted-foreground">
          {alert?.description ?? copy("admin:auto.reviewWorkspace.theAutomaticVerificationStatusMayBeIncompletePlease")}
        </span>
      </div>
      <Button asChild variant="outline" size="sm">
        <Link to="/admin/review/overview">{copy("admin:auto.reviewWorkspace.viewReviewOverview")}</Link>
      </Button>
    </div>
  );
}

function ReviewQueueItem({
  submission,
  active,
  onPreview,
  onSelect
}: {
  submission: ReviewSubmission;
  active: boolean;
  onPreview: () => void;
  onSelect: () => void;
}) {
  const snapshot = submission.current_snapshot;
  const progress = reviewProgressPresentation({ progress: submission.review_progress });
  const queueBucket = reviewQueueBucket(submission.review_progress);
  const queuePresentation = reviewQueueBucketPresentation(queueBucket);
  return (
    <button
      type="button"
      aria-pressed={active}
      onFocus={onPreview}
      onMouseEnter={onPreview}
      onClick={onSelect}
      className={`w-full rounded-lg border p-3 text-left transition-colors ${
        active ? "border-primary bg-primary/10" : "border-border bg-card hover:bg-muted/50"
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate font-medium">{snapshot?.plugin_name ?? copy("admin:auto.reviewArchive.submitValue", { value1: submission.id })}</div>
          <div className="mt-1 truncate text-xs text-muted-foreground">{snapshot?.repo_name ?? snapshot?.repo_url}</div>
        </div>
        <Badge
          variant="outline"
          className={`shrink-0 ${queueBadgeClass(queuePresentation.tone)}`}
          title={queuePresentation.description}
        >
          {queuePresentation.label}
        </Badge>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1">
          <CircleUserRound className="h-3.5 w-3.5" />
          {submission.author_name ?? copy("admin:auto.reviewWorkspace.userValue", { value1: submission.author_id })}
        </span>
        <span>{reviewSubmissionWaitLabel(submission.submitted_at ?? submission.created_at)}</span>
      </div>
      <div className="mt-2 rounded-md border border-border/70 bg-muted/30 p-2">
        <div className="flex items-center justify-between gap-2 text-xs">
          <span className="font-medium">{progress.title}</span>
          {progress.findingLabel && <span className="shrink-0 text-muted-foreground">{progress.findingLabel}</span>}
        </div>
        <div className="mt-1 text-xs text-muted-foreground">{progress.nextActorLabel}</div>
      </div>
      <div className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
        <span>{reviewSubmissionStatusLabel(submission.status)}</span>
        <span>{copy("admin:auto.reviewWorkspace.manualUnresolved")} {submission.review_counts.unresolved}</span>
        {submission.review_counts.critical > 0 && (
          <span className="text-red-300">{reviewSeverityLabel("critical")} {submission.review_counts.critical}</span>
        )}
        {submission.review_counts.major > 0 && (
          <span className="text-orange-300">{reviewSeverityLabel("major")} {submission.review_counts.major}</span>
        )}
      </div>
    </button>
  );
}

export default function ReviewWorkspace() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const linkedSubmissionId = linkedReviewSubmissionId(searchParams.get("submission"));
  const deepLinkFindingId = parseDeepLinkFindingId(searchParams.get("finding"));
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [queueFilter, setQueueFilter] = useState<ReviewQueueFilter>(
    linkedSubmissionId === null ? "reviewer" : "all",
  );
  const [selectedId, setSelectedId] = useState<number | null>(() => {
    if (linkedSubmissionId !== null) {
      return linkedSubmissionId;
    }
    if (typeof window === "undefined") return null;
    const storedValue = Number(window.localStorage.getItem(SELECTED_SUBMISSION_STORAGE_KEY));
    return Number.isFinite(storedValue) && storedValue > 0 ? storedValue : null;
  });
  const [commentForm, setCommentForm] = useState<ReviewCommentPayload>({
    severity: "minor",
    target_area: "metadata",
    target_ref: "",
    body: ""
  });
  const [decisionSummary, setDecisionSummary] = useState("");
  const [editingCommentId, setEditingCommentId] = useState<number | null>(null);
  const [threadSelection, setThreadSelection] = useState<FindingThreadSelection>({ source: "deepLink" });

  const listParams = useMemo(() => {
    const trimmedQuery = q.trim();
    if (!trimmedQuery && page === 1 && queueFilter === "reviewer") {
      return REVIEW_WORKSPACE_LIST_PARAMS;
    }

    return {
      ...REVIEW_WORKSPACE_LIST_PARAMS,
      q: trimmedQuery || undefined,
      responsibility: queueFilter === "all" ? undefined : queueFilter,
      page,
    };
  }, [page, q, queueFilter]);

  const submissionsQuery = useReviewSubmissions(listParams);
  const operationsQuery = useReviewOperations();
  const submissions = useMemo(() => submissionsQuery.data?.items ?? [], [submissionsQuery.data?.items]);
  const queueCounts = {
    reviewer: submissionsQuery.data?.facets.reviewer ?? 0,
    author: submissionsQuery.data?.facets.author ?? 0,
    system: submissionsQuery.data?.facets.system ?? 0,
  };
  const allOpenCount = queueCounts.reviewer + queueCounts.author + queueCounts.system;
  const visibleSubmissions = useMemo(
    () => filterReviewQueue(submissions, queueFilter),
    [queueFilter, submissions],
  );
  const pagination = reviewPaginationPresentation(submissionsQuery.data, {
    fallbackPage: page,
    fallbackTotal: visibleSubmissions.length,
    itemLabel: queueFilter === "all" ? copy("admin:auto.reviewWorkspace.openApplications") : copy("admin:auto.reviewWorkspace.currentQueueApplications"),
    facetLabel: copy("admin:auto.reviewWorkspace.theNumberOfQueuesIsTheStatisticsOf"),
  });
  const prefetchSubmission = usePrefetchReviewSubmission();
  /*
    显式选择不会被队列筛选丢弃（R7.2）：`activeReviewSubmissionId` 只在无人选过时
    回落到列表第一条，选中项被筛掉时照旧返回它，中栏继续渲染那条详情。
  */
  const activeSelectedId = linkedSubmissionId ?? activeReviewSubmissionId(
    selectedId,
    visibleSubmissions.map((submission) => submission.id),
  );
  const detailQuery = useReviewSubmission(activeSelectedId);
  const timelineQuery = useReviewTimeline(activeSelectedId);
  const { refetch: refetchTimeline } = timelineQuery;
  /*
    中栏渲染什么只看「详情加载出来了没有」，不看 `status`、不看 `next_actor`（R7.1）。
    这里以前按 `status` 收窄成 `null`，于是选中一条非 submitted / in_review 的投稿时
    中栏会说「请选择一条投稿」——明明选了。渲染分支的收窄改由 `archivedView` 负责，
    它与完整视图互斥，同一条投稿只会命中一个分支。
  */
  const loadedDetail = detailQuery.data ?? null;
  const mutations = useReviewMutations(activeSelectedId);
  const approvalGateQuery = useReviewApprovalGate(activeSelectedId);
  const { refetch: refetchApprovalGate } = approvalGateQuery;
  const approvalGate = approvalGateQuery.data;
  const humanReview = approvalGate?.human_review ?? loadedDetail?.review_counts;

  /*
    「能不能改」由是否存在 open case 决定，与 `status` 无关：已关闭投稿也要能在右栏
    读到当时那一轮的意见（R6.3），这正是 R6.3 / R6.4 的条件写法。
  */
  const referencedCase = loadedDetail?.review_cases.find(
    (item) => item.id === loadedDetail.current_review_case_id,
  ) ?? null;
  const currentCase = referencedCase?.status === "open"
    ? referencedCase
    : loadedDetail?.review_cases.find((item) => item.status === "open") ?? null;
  const displayedCase = currentCase ?? referencedCase;
  const comments = displayedCase?.comments ?? [];
  /**
   * 已关闭投稿的只读归档视图数据（R6.1 / R6.2）。一次算齐投稿、快照、终态呈现与
   * 结论摘要，渲染处只判一次 `archivedView` 就能全部收窄，不必再逐个 `?.`。终态
   * 文案取 `reviewTerminalPresentation`，与归档页同源，不另造一套说法。
   */
  const archivedView = loadedDetail?.status === "closed"
    ? {
        submission: loadedDetail,
        snapshot: loadedDetail.current_snapshot ?? null,
        terminal: reviewTerminalPresentation(loadedDetail.terminal_kind, loadedDetail.decision),
        decisionSummary: referencedCase?.decision_summary?.trim() || null,
      }
    : null;
  /*
    投稿打不开时中栏就地说明（R6.6），不重定向。404 是「这条投稿不存在」，其余
    （网络不可用记为 status 0、5xx、权限等）都归到「详情没加载成功」。
  */
  const detailErrorStatus = detailQuery.isError ? normalizeError(detailQuery.error).status ?? null : null;
  const isDetailMissing = detailErrorStatus === 404;
  const showDetailError = activeSelectedId !== null && detailQuery.isError && loadedDetail === null;
  /**
   * 选中项被当前队列筛选排除（R7.2 / R7.3 / R7.4）。队列归属只能从 `loadedDetail`
   * 读——被排除的那条根本不在 `visibleSubmissions` 里，列表项拿不到它的
   * `review_progress`。判定限定在仍然进行中的投稿：已关闭与草稿不属于任何进行中
   * 队列，切到「全部进行中」也不会把它们列出来，给提示条等于开空头承诺（那两种
   * 情况分别由只读归档视图与 `draft` 重定向覆盖）。最后一条 `some` 是保险：列表
   * 里真有这一项时不给提示条，免得筛选口径与详情数据有偏差时提示条自相矛盾。
   */
  const selectedQueueBucket = loadedDetail !== null
    && loadedDetail.id === activeSelectedId
    && (loadedDetail.status === "submitted" || loadedDetail.status === "in_review")
    ? reviewQueueBucket(loadedDetail.review_progress)
    : null;
  const filteredOutSelection = activeSelectedId !== null
    && selectedQueueBucket !== null
    && queueFilter !== "all"
    && selectedQueueBucket !== queueFilter
    && !visibleSubmissions.some((submission) => submission.id === activeSelectedId)
    ? { submissionId: activeSelectedId, queueLabel: queueFilterLabel(selectedQueueBucket) }
    : null;
  /**
   * 一次只展开一条：页面只有这一个「哪条意见的线程正在展开」的真源，Sheet 也只
   * 有一个实例。展开目标从 state 与 URL 纯推导，不用 effect 同步初始值；深链的
   * id 必须能在当前投稿的意见里查到，查不到就保持无展开。
   */
  const requestedThreadFindingId = threadSelection.source === "manual"
    ? threadSelection.findingId
    : deepLinkFindingId;
  const openThreadComment = requestedThreadFindingId === null
    ? null
    : (comments.find((item) => item.id === requestedThreadFindingId) ?? null);
  const invalidateFindingThread = useInvalidateReviewFindingThread(activeSelectedId);
  const snapshot = loadedDetail?.current_snapshot;
  /*
    证据 / 结构化差异 / 检查矩阵三个查询只服务中栏的完整视图。只读归档视图不渲染这
    三块面板（R6.1 / R6.4），而 `snapshot` 现在对已关闭投稿也有值，照旧按 `snapshot.id`
    启用就会为归档回看白发三个请求——启用条件在归档视图下收窄为 `null`。
  */
  const inspectedSnapshotId = archivedView ? null : snapshot?.id ?? null;
  const evidenceQuery = useReviewEvidence(activeSelectedId, inspectedSnapshotId);
  const findingDiffQuery = useReviewFindingDiff(activeSelectedId, inspectedSnapshotId);
  const { refetch: refetchFindingDiff } = findingDiffQuery;
  const { refetch: refetchEvidence } = evidenceQuery;
  const checkMatrixQuery = useReviewCheckMatrix(activeSelectedId, inspectedSnapshotId);
  const matrixChecks = checkMatrixQuery.data?.checks ?? [];
  const selectedProgress = reviewProgressPresentation({
    progress: loadedDetail?.review_progress,
    matrixChecks,
  });
  const canStartReviewFromStatus = loadedDetail?.status === "submitted" && (
    loadedDetail.review_progress?.phase === "awaiting_human"
    || loadedDetail.review_progress?.phase === "degraded_review"
    || (!loadedDetail.review_progress && matrixChecks.length > 0 &&
      matrixChecks.every(
        (check) => check.conclusion === "passed" || check.conclusion === "waived",
      ))
  );
  const actionableSystemCheck = checkMatrixQuery.data?.checks.find(
    (check) => check.conclusion === "error" || check.conclusion === "stale"
  ) ?? checkMatrixQuery.data?.checks.find(
    (check) => check.execution_state === "idle" && check.conclusion == null
  ) ?? null;
  const evidenceRuns = evidenceQuery.data?.runs ?? [];
  const isBusy = Object.values(mutations).some((mutation) => mutation.isPending);
  const isSynchronizing = submissionsQuery.isFetching || detailQuery.isFetching
    || timelineQuery.isFetching
    || evidenceQuery.isFetching || findingDiffQuery.isFetching
    || checkMatrixQuery.isFetching || approvalGateQuery.isFetching
    || operationsQuery.isFetching;
  const matrixSignal = checkMatrixQuery.data?.checks
    .map((check) => `${check.check_id}:${check.execution_state}:${check.conclusion ?? ""}:${check.job_id ?? ""}:${check.evidence_run_id ?? ""}`)
    .join(",") ?? "";

  useEffect(() => {
    if (!matrixSignal) return;
    void refetchApprovalGate();
    if (checkMatrixQuery.data?.checks.some((check) => check.evidence_run_id)) {
      void refetchEvidence();
      void refetchFindingDiff();
    }
    void refetchTimeline();
  }, [
    checkMatrixQuery.data?.checks,
    matrixSignal,
    refetchApprovalGate,
    refetchEvidence,
    refetchFindingDiff,
    refetchTimeline
  ]);

  /*
    深链只对 `draft` 做重定向（R6.5）：草稿还没送审，工作台没有可看的东西，回到审核
    总览。`closed` 不再弹回归档页——归档卡片的「查看详情」指向这里，弹回去就等于这
    条路走不通，改为在中栏渲染只读归档视图（R6.1）。投稿不存在或加载失败也不重定向，
    在中栏就地说明（R6.6）。
  */
  useEffect(() => {
    if (linkedSubmissionId === null || loadedDetail?.id !== linkedSubmissionId) return;
    if (loadedDetail.status === "draft") {
      navigate("/admin/review/overview", { replace: true });
    }
  }, [linkedSubmissionId, loadedDetail, navigate]);

  const clearLinkedSubmission = () => {
    if (!searchParams.has("submission")) return;
    const nextSearchParams = new URLSearchParams(searchParams);
    nextSearchParams.delete("submission");
    setSearchParams(nextSearchParams, { replace: true });
  };

  const synchronize = async () => {
    await Promise.all([
      submissionsQuery.refetch(),
      activeSelectedId ? detailQuery.refetch() : Promise.resolve(),
      activeSelectedId ? timelineQuery.refetch() : Promise.resolve(),
      activeSelectedId ? approvalGateQuery.refetch() : Promise.resolve(),
      activeSelectedId && inspectedSnapshotId ? evidenceQuery.refetch() : Promise.resolve(),
      activeSelectedId && inspectedSnapshotId ? findingDiffQuery.refetch() : Promise.resolve(),
      activeSelectedId && inspectedSnapshotId ? checkMatrixQuery.refetch() : Promise.resolve(),
      operationsQuery.refetch(),
    ]);
  };

  const runAction = async (action: () => Promise<unknown>, success: string) => {
    try {
      await action();
      notifySuccess(success);
      return true;
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.reviewWorkspace.auditOperationFailed"),
        userMessage: copy("admin:auto.reviewWorkspace.theAuditOperationWasNotSuccessfulPleaseCheck"),
        context: { module: "admin.review.workspace" }
      });
      return false;
    }
  };

  /** 点另一条意见：同一个 Sheet 换内容；点已展开那条之外的任何一条都走这里。 */
  const openFindingThread = (findingId: number) => {
    setThreadSelection({ source: "manual", findingId });
  };

  const closeFindingThread = () => {
    setThreadSelection({ source: "manual", findingId: null });
  };

  const selectSubmission = (submissionId: number) => {
    clearLinkedSubmission();
    setEditingCommentId(null);
    closeFindingThread();
    setSelectedId(submissionId);
    if (typeof window !== "undefined") {
      window.localStorage.setItem(SELECTED_SUBMISSION_STORAGE_KEY, String(submissionId));
    }
  };

  const submitComment = () => {
    if (!currentCase || !commentForm.body.trim()) return;
    runAction(
      () => mutations.addComment.mutateAsync({
        caseId: currentCase.id,
        payload: {
          ...commentForm,
          target_ref: commentForm.target_ref?.trim() || null,
          body: commentForm.body.trim()
        }
      }),
      copy("admin:auto.reviewWorkspace.reviewCommentsHaveBeenAdded")
    );
    setCommentForm((current) => ({ ...current, body: "", target_ref: "" }));
  };

  const submitCommentEdit = async (commentId: number, payload: ReviewCommentUpdatePayload) => {
    await mutations.updateComment.mutateAsync({ commentId, payload });
    notifySuccess(copy("admin:auto.reviewWorkspace.theReviewCommentHasBeenUpdated"));
    setEditingCommentId(null);
  };

  return (
    <div className="flex min-h-[680px] flex-col gap-4 2xl:h-[calc(100vh-8rem)]">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.reviewWorkspace.reviewWorkspace")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.reviewWorkspace.selectTheApplicationOnTheLeftViewThe")}</p>
        </div>
        <div className="flex items-center gap-3">
          <Button variant="outline" onClick={() => void synchronize()} disabled={isSynchronizing}>
            <RefreshCw className={`mr-2 h-4 w-4 ${isSynchronizing ? "animate-spin" : ""}`} />
            {copy("admin:auto.reviewWorkspace.synchronous")}
          </Button>
        </div>
      </div>

      <ReviewInfrastructureNotice
        operations={operationsQuery.data}
        isError={operationsQuery.isError}
      />

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 md:grid-cols-[minmax(240px,280px)_minmax(360px,1fr)] 2xl:grid-cols-[320px_minmax(0,1fr)_360px]">
        <aside className="flex min-h-[32rem] flex-col rounded-lg border bg-card 2xl:min-h-0">
          <div className="space-y-3 border-b p-3">
            <div className="relative">
              <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input
                value={q}
                onChange={(event) => {
                  clearLinkedSubmission();
                  setQ(event.target.value);
                  setPage(1);
                }}
                placeholder={copy("admin:auto.reviewWorkspace.searchPluginsRepositories")}
                className="pl-9"
              />
            </div>
            <div className="grid grid-cols-2 gap-2" aria-label={copy("admin:auto.reviewWorkspace.filterByNextResponsibleParty")}>
              {([
                ["reviewer", queueFilterLabel("reviewer"), queueCounts.reviewer],
                ["author", queueFilterLabel("author"), queueCounts.author],
                ["system", queueFilterLabel("system"), queueCounts.system],
                ["all", queueFilterLabel("all"), allOpenCount],
              ] as const).map(([value, label, count]) => (
                <Button
                  key={value}
                  type="button"
                  variant={queueFilter === value ? "secondary" : "outline"}
                  size="sm"
                  className="justify-between"
                  aria-pressed={queueFilter === value}
                  onClick={() => {
                    clearLinkedSubmission();
                    setQueueFilter(value);
                    setPage(1);
                  }}
                >
                  <span>{label}</span>
                  <span className="text-xs text-muted-foreground">{count}</span>
                </Button>
              ))}
            </div>
            <div className="text-xs text-muted-foreground">
              {pagination.summary}
            </div>
          </div>
          {/*
            选中项被当前筛选排除时的提示条（R7.3 / R7.4 / R7.5）。放在列表容器之外、
            列表上方，滚动列表时不会被卷走。切换按钮把选择显式写回 state 再清掉
            `?submission=`，于是不管这条是深链来的还是点出来的，切完队列选中项都不变。
          */}
          {filteredOutSelection && (
            <div className="space-y-2 border-b border-orange-500/30 bg-orange-500/10 px-3 py-2 text-xs text-orange-200">
              <p>
                {copy("admin:auto.reviewWorkspace.theSelectedSubmissionIsInTheValueQueue", {
                  value1: filteredOutSelection.queueLabel,
                })}
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setSelectedId(filteredOutSelection.submissionId);
                  clearLinkedSubmission();
                  setQueueFilter("all");
                  setPage(1);
                }}
              >
                {copy("admin:auto.reviewWorkspace.switchToAllInProgress")}
              </Button>
            </div>
          )}
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
            {submissionsQuery.isLoading && Array.from({ length: 6 }).map((_, index) => (
              <Skeleton key={index} className="h-24 rounded-lg" />
            ))}
            {!submissionsQuery.isLoading && visibleSubmissions.length === 0 && (
              <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                {allOpenCount === 0 ? copy("admin:auto.reviewWorkspace.thereAreCurrentlyNoOpenReviewRequests") : copy("admin:auto.reviewWorkspace.thisQueueIsCurrentlyEmpty")}
              </div>
            )}
            {visibleSubmissions.map((submission) => (
              <ReviewQueueItem
                key={submission.id}
                submission={submission}
                active={submission.id === activeSelectedId}
                onPreview={() => prefetchSubmission(submission.id)}
                onSelect={() => selectSubmission(submission.id)}
              />
            ))}
          </div>
          {pagination.hasMultiplePages && (
            <div className="flex items-center justify-between gap-2 border-t p-3">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!submissionsQuery.data?.has_prev || submissionsQuery.isFetching}
                onClick={() => {
                  clearLinkedSubmission();
                  setPage((current) => Math.max(1, current - 1));
                }}
              >
                {copy("admin:auto.plugins.previousPage")}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!submissionsQuery.data?.has_next || submissionsQuery.isFetching}
                onClick={() => {
                  clearLinkedSubmission();
                  setPage((current) => current + 1);
                }}
              >
                {copy("admin:auto.plugins.nextPage")}
              </Button>
            </div>
          )}
        </aside>

        <section className="min-h-[44rem] overflow-y-auto rounded-lg border bg-card 2xl:min-h-0">
          {/*
            中栏四个分支互斥，且都不看 `status` / `next_actor`（R7.1）：未选择、加载中、
            加载失败、已加载（只读归档视图与完整视图二选一）。
          */}
          {!loadedDetail && detailQuery.isLoading && (
            <div className="space-y-4 p-5">
              <Skeleton className="h-8 w-64" />
              <Skeleton className="h-40 w-full" />
              <Skeleton className="h-32 w-full" />
            </div>
          )}
          {showDetailError && (
            <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
              <TriangleAlert className="h-6 w-6 text-orange-300" />
              <div className="space-y-1">
                <p className="font-medium">{copy("admin:auto.reviewWorkspace.thisSubmissionCannotBeOpened")}</p>
                <p className="text-sm text-muted-foreground">
                  {isDetailMissing
                    ? copy("admin:auto.reviewWorkspace.theSubmissionDoesNotExistItMay")
                    : copy("admin:auto.reviewWorkspace.theSubmissionDetailFailedToLoadCheck")}
                </p>
              </div>
              {/*
                重试就地重新拉这条详情（R7.8）：`activeSelectedId` 不变，所以左栏该项
                的选中高亮留着，也不会退回未选择空态。
              */}
              <div className="flex flex-wrap items-center justify-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={detailQuery.isFetching}
                  onClick={() => void detailQuery.refetch()}
                >
                  <RefreshCw className={`mr-2 h-4 w-4 ${detailQuery.isFetching ? "animate-spin" : ""}`} />
                  {copy("admin:auto.reviewWorkspace.reloadSubmissionDetail")}
                </Button>
                <Button asChild variant="outline" size="sm">
                  <Link to="/admin/review/archive">{copy("admin:auto.reviewWorkspace.backToReviewArchive")}</Link>
                </Button>
              </div>
            </div>
          )}
          {/* 未选择空态只在真的没有选中项时出现（R7.3 / R7.6）。 */}
          {activeSelectedId === null && (
            <div className="flex h-full items-center justify-center text-muted-foreground">
              {copy("admin:auto.reviewWorkspace.pleaseSelectAReviewRequest")}
            </div>
          )}
          {/*
            已关闭投稿的只读归档视图（R6.1 / R6.2）：快照信息、状态标识与最终结论都在，
            但没有决策区、没有意见输入（R6.4）——这一屏是回看，不是操作。
          */}
          {archivedView && (
            <div className="space-y-4 p-5">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
                <div className="min-w-0">
                  <h3 className="max-w-full break-words text-xl font-semibold [overflow-wrap:anywhere] sm:truncate">
                    {archivedView.snapshot?.plugin_name
                      ?? copy("admin:auto.reviewArchive.submitValue", { value1: archivedView.submission.id })}
                  </h3>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {archivedView.snapshot?.short_description ?? copy("admin:auto.reviewWorkspace.noProfileYet")}
                  </p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {copy("admin:auto.reviewWorkspace.contributor")}{" "}
                    {archivedView.submission.author_name
                      ?? copy("admin:auto.reviewWorkspace.userValue", { value1: archivedView.submission.author_id })}
                    {" · "}
                    {copy("admin:auto.reviewArchive.closingTime")}{" "}
                    {archivedView.submission.closed_at
                      ? formatDateTime(archivedView.submission.closed_at, currentLocale())
                      : "-"}
                  </p>
                </div>
                <Badge variant="outline">{reviewSubmissionStatusLabel(archivedView.submission.status)}</Badge>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Archive className="h-4 w-4" />
                    {copy("admin:auto.reviewWorkspace.readOnlyArchiveRecord")}
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline" className={terminalBadgeClass(archivedView.terminal.tone)}>
                      {archivedView.terminal.label}
                    </Badge>
                    <span className="text-muted-foreground">{archivedView.terminal.description}</span>
                  </div>
                  <p className="text-muted-foreground">
                    {copy("admin:auto.reviewWorkspace.thisSubmissionIsClosedTheContentBelow")}
                  </p>
                  {archivedView.decisionSummary && (
                    <div>
                      <Label className="text-muted-foreground">
                        {copy("admin:auto.reviewWorkspace.reviewConclusionSummary")}
                      </Label>
                      <p className="mt-1 whitespace-pre-wrap">{archivedView.decisionSummary}</p>
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <GitBranch className="h-4 w-4" />
                    {copy("admin:auto.reviewWorkspace.githubSnapshot")}
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  <div className="grid min-w-0 gap-3 md:grid-cols-2">
                    <div className="min-w-0">
                      <Label className="text-muted-foreground">{copy("admin:auto.reviewWorkspace.storehouse")}</Label>
                      <div className="mt-1 truncate">
                        {archivedView.snapshot?.repo_owner}/{archivedView.snapshot?.repo_name}
                      </div>
                    </div>
                    <div className="min-w-0">
                      <Label className="text-muted-foreground">{copy("admin:auto.reviewWorkspace.submit")}</Label>
                      <div className="mt-1 truncate font-mono">
                        {archivedView.snapshot?.resolved_commit ?? archivedView.snapshot?.submitted_ref ?? "-"}
                      </div>
                    </div>
                  </div>
                  {archivedView.snapshot?.repo_url && (
                    <Button asChild variant="outline" size="sm">
                      <a href={archivedView.snapshot.repo_url} target="_blank" rel="noreferrer">
                        <ExternalLink className="mr-2 h-4 w-4" />
                        {copy("admin:auto.reviewWorkspace.openGithub")}
                      </a>
                    </Button>
                  )}
                </CardContent>
              </Card>

              <ReviewTimeline
                items={timelineQuery.data ?? []}
                isLoading={timelineQuery.isLoading}
                isError={timelineQuery.isError}
              />
            </div>
          )}
          {loadedDetail && !archivedView && (
            <div className="space-y-4 p-5">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
                <div className="min-w-0">
                  <h3 className="max-w-full break-words text-xl font-semibold [overflow-wrap:anywhere] sm:truncate">{snapshot?.plugin_name ?? copy("admin:auto.reviewArchive.submitValue", { value1: loadedDetail.id })}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{snapshot?.short_description ?? copy("admin:auto.reviewWorkspace.noProfileYet")}</p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {copy("admin:auto.reviewWorkspace.contributor")} {loadedDetail.author_name ?? copy("admin:auto.reviewWorkspace.userValue", { value1: loadedDetail.author_id })}
                    {" · "}
                    {reviewSubmissionWaitLabel(loadedDetail.submitted_at ?? loadedDetail.created_at)}
                  </p>
                </div>
                <Badge variant="outline">{reviewSubmissionStatusLabel(loadedDetail.status)}</Badge>
              </div>

              {/*
                决策区（R2.1–R2.7）。审核员唯一要做的判断放在标题卡正下方、其余区块
                之前，区块内自上而下是「结论摘要 → 门禁阻塞原因 → 通过 / 例外通过 /
                拒绝」：启用条件与禁用原因都排在被它们左右的按钮之前，DOM 顺序即视觉
                顺序，读屏与 Tab 走的也是这个次序。只有两态：存在 open case 时展开三
                件套，否则收起为一行「后续处理方」（`submitted` 时带接手按钮）。
              */}
              {currentCase ? (
                <Card>
                  <CardContent className="space-y-3 p-4">
                    <Textarea
                      value={decisionSummary}
                      onChange={(event) => setDecisionSummary(event.target.value)}
                      placeholder={copy("admin:auto.reviewWorkspace.summaryOfAuditConclusions")}
                      aria-label={copy("admin:auto.reviewWorkspace.summaryOfAuditConclusions")}
                      rows={3}
                    />
                    {/*
                      门禁阻塞原因就地逐条渲染，文案与呈现沿用 ReviewApprovalGatePanel，
                      审核员不必滚到门禁卡片就能读全禁用原因（R2.3）。
                    */}
                    {approvalGate?.blockers.map((blocker) => (
                      <div
                        key={blocker.code}
                        className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-200"
                      >
                        {blocker.message}
                        {blocker.overrideable && (
                          <span className="ml-2 text-xs">
                            {copy("admin:auto.reviewApprovalGatePanel.exceptionsCanBePassedAfterFillingInThe")}
                          </span>
                        )}
                      </div>
                    ))}
                    <div className="flex flex-wrap gap-2">
                      <Button
                        disabled={isBusy || !approvalGate?.can_approve}
                        onClick={() => runAction(
                          () => mutations.approveCase.mutateAsync({ caseId: currentCase.id, summary: decisionSummary, force: false }),
                          copy("admin:auto.reviewWorkspace.reviewPassed")
                        )}
                      >
                        <CheckCircle2 className="mr-2 h-4 w-4" />
                        {copy("admin:auto.reviewCheckPresentation.pass")}
                      </Button>
                      {approvalGate?.override_allowed && (
                        <Button
                          variant="outline"
                          disabled={isBusy || !decisionSummary.trim()}
                          onClick={() => runAction(
                            () => mutations.approveCase.mutateAsync({ caseId: currentCase.id, summary: decisionSummary, force: true }),
                            copy("admin:auto.reviewWorkspace.reasonsDocumentedAndExceptionPassed")
                          )}
                        >
                          <CheckCircle2 className="mr-2 h-4 w-4" />
                          {copy("admin:auto.reviewWorkspace.exceptionPassed")}
                        </Button>
                      )}
                      <Button
                        variant="outline"
                        disabled={isBusy}
                        onClick={() => runAction(
                          () => mutations.rejectCase.mutateAsync({ caseId: currentCase.id, summary: decisionSummary }),
                          copy("admin:auto.reviewWorkspace.reviewRejected")
                        )}
                      >
                        <XCircle className="mr-2 h-4 w-4" />
                        {copy("admin:auto.reviewWorkspace.turnDown")}
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              ) : (
                <Card>
                  <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
                    <p className="min-w-0 text-sm text-muted-foreground">{selectedProgress.nextActorLabel}</p>
                    {loadedDetail.status === "submitted" && (
                      <Button
                        className="shrink-0"
                        disabled={isBusy}
                        onClick={() => runAction(
                          () => mutations.startReview.mutateAsync({ submissionId: loadedDetail.id }),
                          copy("admin:auto.reviewWorkspace.manualReviewHasBeenTakenOver"),
                        )}
                      >
                        <Timer className="mr-2 h-4 w-4" />
                        {copy("admin:auto.reviewWorkspace.takeOverManualReview")}
                      </Button>
                    )}
                  </CardContent>
                </Card>
              )}

              <Card className={progressToneClass(selectedProgress.tone)}>
                <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex min-w-0 items-start gap-3">
                    <TriangleAlert className="mt-0.5 h-5 w-5 shrink-0" />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold">{selectedProgress.title}</span>
                        {selectedProgress.findingLabel && (
                          <Badge variant="outline">{selectedProgress.findingLabel}</Badge>
                        )}
                      </div>
                      <p className="mt-1 text-sm text-muted-foreground">{selectedProgress.description}</p>
                      <p className="mt-2 text-xs font-medium">{selectedProgress.nextActorLabel}</p>
                    </div>
                  </div>
                  {/*
                    「接手人工审核」只保留决策区收起态那一个入口（R2.6）：凡是
                    `canStartReviewFromStatus` 成立的场景 `status` 必为 `submitted`，
                    收起态一定已经渲染了同一个按钮，这里再放一个就是同屏重复。本卡只
                    留「读取验证状态」这类系统侧动作。
                  */}
                  {selectedProgress.actionLabel && !canStartReviewFromStatus && actionableSystemCheck && activeSelectedId && snapshot?.id && (
                    <Button
                      variant="outline"
                      className="shrink-0"
                      disabled={mutations.enqueueReviewCheckJob.isPending}
                      onClick={() => void runAction(
                        () => mutations.enqueueReviewCheckJob.mutateAsync({
                          submissionId: activeSelectedId,
                          snapshotId: snapshot.id,
                          checkId: actionableSystemCheck.check_id
                        }),
                        copy("admin:auto.reviewWorkspace.githubVerifiesThatTheStatusReadTaskHas")
                      )}
                    >
                      <RefreshCw className="mr-2 h-4 w-4" />
                      {selectedProgress.actionLabel}
                    </Button>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <GitBranch className="h-4 w-4" />
                    {copy("admin:auto.reviewWorkspace.githubSnapshot")}
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  <div className="grid min-w-0 gap-3 md:grid-cols-2">
                    <div className="min-w-0">
                      <Label className="text-muted-foreground">{copy("admin:auto.reviewWorkspace.storehouse")}</Label>
                      <div className="mt-1 truncate">{snapshot?.repo_owner}/{snapshot?.repo_name}</div>
                    </div>
                    <div className="min-w-0">
                      <Label className="text-muted-foreground">{copy("admin:auto.reviewWorkspace.submit")}</Label>
                      <div className="mt-1 truncate font-mono">{snapshot?.resolved_commit ?? snapshot?.submitted_ref ?? "-"}</div>
                    </div>
                  </div>
                  {snapshot?.repo_url && (
                    <Button asChild variant="outline" size="sm">
                      <a href={snapshot.repo_url} target="_blank" rel="noreferrer">
                        <ExternalLink className="mr-2 h-4 w-4" />
                        {copy("admin:auto.reviewWorkspace.openGithub")}
                      </a>
                    </Button>
                  )}
                </CardContent>
              </Card>

              <ReviewApprovalGatePanel
                key={`${activeSelectedId ?? "none"}:${approvalGate?.automated_check.evidence_run_id ?? "none"}`}
                gate={approvalGate}
                isLoading={approvalGateQuery.isLoading}
                isError={approvalGateQuery.isError}
                isMutating={mutations.waiveEvidence.isPending || mutations.revokeEvidenceWaiver.isPending}
                onWaive={(evidenceRunId, reason) => runAction(
                  () => mutations.waiveEvidence.mutateAsync({ evidenceRunId, reason }),
                  copy("admin:auto.reviewWorkspace.thisAutomaticCheckExemptionHasBeenRecorded")
                )}
                onRevoke={(evidenceRunId) => runAction(
                  () => mutations.revokeEvidenceWaiver.mutateAsync({ evidenceRunId }),
                  copy("admin:auto.reviewWorkspace.autocheckExemptionRevoked")
                )}
              />

              <ReviewCheckMatrixPanel
                matrix={checkMatrixQuery.data}
                isLoading={checkMatrixQuery.isLoading}
                isError={checkMatrixQuery.isError}
                pendingCheckId={
                  mutations.enqueueReviewCheckJob.isPending
                    ? mutations.enqueueReviewCheckJob.variables?.checkId ?? null
                    : null
                }
                onRun={(checkId) => {
                  if (!activeSelectedId || !snapshot?.id) return;
                  void runAction(
                    () => mutations.enqueueReviewCheckJob.mutateAsync({
                      submissionId: activeSelectedId,
                      snapshotId: snapshot.id,
                      checkId
                    }),
                    copy("admin:auto.reviewWorkspace.githubVerifiesThatTheStatusReadTaskIs")
                  );
                }}
              />

              <ReviewFindingDiffPanel
                diff={findingDiffQuery.data}
                isLoading={findingDiffQuery.isLoading}
                isError={findingDiffQuery.isError}
              />

              <ReviewEvidencePanel
                runs={evidenceRuns}
                isLoading={evidenceQuery.isLoading}
                isError={evidenceQuery.isError}
              />

              <ReviewTimeline
                items={timelineQuery.data ?? []}
                isLoading={timelineQuery.isLoading}
                isError={timelineQuery.isError}
              />

              <Card>
                <CardContent className="p-4">
                  <SubmissionConversationPanel
                    key={loadedDetail.id}
                    submissionId={loadedDetail.id}
                    admin
                  />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <MessagesSquare className="h-4 w-4" />
                    {copy("admin:auto.reviewWorkspace.manualReviewComments")}
                  </CardTitle>
                </CardHeader>
                <CardContent className="grid gap-3 sm:grid-cols-5">
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">{reviewSeverityLabel("critical")}</div>
                    <div className="text-2xl font-semibold text-red-300">{humanReview?.critical ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">{reviewSeverityLabel("major")}</div>
                    <div className="text-2xl font-semibold text-orange-300">{humanReview?.major ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">{reviewSeverityLabel("minor")}</div>
                    <div className="text-2xl font-semibold">{humanReview?.minor ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">{reviewSeverityLabel("nitpick")}</div>
                    <div className="text-2xl font-semibold">{humanReview?.nitpick ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">{copy("admin:auto.reviewWorkspace.unresolved")}</div>
                    <div className="text-2xl font-semibold">{humanReview?.unresolved ?? 0}</div>
                  </div>
                </CardContent>
              </Card>

            </div>
          )}
        </section>

        <aside className="flex min-h-[28rem] flex-col rounded-lg border bg-card md:col-start-2 2xl:col-start-auto 2xl:min-h-0">
          <div className="border-b p-4">
            <h3 className="font-semibold">{copy("admin:auto.reviewWorkspace.manualReviewComments")}</h3>
            <p className="text-sm text-muted-foreground">{copy("admin:auto.reviewWorkspace.markIssuesBySeverityAndUnblockThemAfter")}</p>
          </div>
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
            {!displayedCase && !archivedView && (
              <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                {copy("admin:auto.reviewWorkspace.youCanAddCommentsAfterTakingOverManual")}
              </div>
            )}
            {/*
              终态提示只说「只读」，不说「接手后可添加」——已关闭投稿没有可接手的东西。
              意见卡片上的解决 / 编辑控件与底部输入区都由 `currentCase` 把门，无 open
              case 时天然不渲染（R6.3 / R6.4）；「讨论」入口保留，历史照样能翻。
            */}
            {archivedView && !displayedCase && (
              <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                {copy("admin:auto.reviewWorkspace.noReviewCommentsWereLeftInThis")}
              </div>
            )}
            {displayedCase && !currentCase && (
              <div className="rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground">
                {copy("admin:auto.reviewWorkspace.theseReviewCommentsAreReadOnlyRecords")}
              </div>
            )}
            {comments.map((comment) => (
              <Card key={comment.id}>
                <CardHeader className="space-y-2 pb-2">
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant="outline" className={findingSeverityClass(comment.severity)}>
                      {findingSeverityLabel(comment.severity)}
                    </Badge>
                    <Badge variant={comment.is_resolved ? "secondary" : "outline"}>
                      {comment.is_resolved ? copy("admin:auto.reviewWorkspace.resolved") : copy("admin:auto.reviewWorkspace.unresolved")}
                    </Badge>
                  </div>
                  <div className="min-w-0 break-words text-xs text-muted-foreground [overflow-wrap:anywhere]">
                    {findingTargetAreaLabel(comment.target_area)}{comment.target_ref ? ` · ${comment.target_ref}` : ""}
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  {currentCase && editingCommentId === comment.id ? (
                    <ReviewFindingEditForm
                      comment={comment}
                      isSubmitting={mutations.updateComment.isPending}
                      onCancel={() => setEditingCommentId(null)}
                      onSubmit={(payload) => submitCommentEdit(comment.id, payload)}
                    />
                  ) : (
                    <>
                      <p className="whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere]">
                        {comment.body}
                      </p>
                      <div className="flex flex-wrap gap-2">
                        <Button
                          variant="outline"
                          size="sm"
                          aria-haspopup="dialog"
                          onClick={() => openFindingThread(comment.id)}
                        >
                          <MessagesSquare className="mr-2 h-4 w-4" />
                          {copy("admin:auto.reviewWorkspace.discussionValue", {
                            value1: comment.thread?.message_count ?? 0,
                          })}
                        </Button>
                        {currentCase && (
                          <>
                            <Button
                              variant="outline"
                              size="sm"
                              disabled={isBusy}
                              onClick={() => runAction(
                                () => comment.is_resolved
                                  ? mutations.reopenComment.mutateAsync(comment.id)
                                  : mutations.resolveComment.mutateAsync(comment.id),
                                comment.is_resolved ? copy("admin:auto.reviewWorkspace.commentsHaveBeenReopened") : copy("admin:auto.reviewWorkspace.commentResolved")
                              )}
                            >
                              <CircleDot className="mr-2 h-4 w-4" />
                              {comment.is_resolved ? copy("admin:auto.reviewWorkspace.reopen") : copy("admin:auto.reviewWorkspace.markResolved")}
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              disabled={isBusy}
                              onClick={() => setEditingCommentId(comment.id)}
                            >
                              <Pencil className="mr-2 h-4 w-4" />
                              {copy("admin:auto.reviewWorkspace.edit")}
                            </Button>
                          </>
                        )}
                      </div>
                    </>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
          {currentCase && (
            <div className="space-y-3 border-t p-4">
              <div className="grid grid-cols-2 gap-2">
                <Select
                  value={commentForm.severity}
                  onValueChange={(value) => setCommentForm((current) => ({ ...current, severity: value as ReviewComment["severity"] }))}
                >
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {reviewSeverityOptions().map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
                  </SelectContent>
                </Select>
                <Select
                  value={commentForm.target_area}
                  onValueChange={(value) => setCommentForm((current) => ({ ...current, target_area: value as ReviewComment["target_area"] }))}
                >
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {reviewTargetAreaOptions().map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <Input
                value={commentForm.target_ref ?? ""}
                onChange={(event) => setCommentForm((current) => ({ ...current, target_ref: event.target.value }))}
                placeholder={copy("admin:auto.reviewWorkspace.targetFileFieldSuchAsPluginToml")}
              />
              <Textarea
                value={commentForm.body}
                onChange={(event) => setCommentForm((current) => ({ ...current, body: event.target.value }))}
                placeholder={copy("admin:auto.reviewWorkspace.addReviewComment")}
                rows={4}
              />
              <Button className="w-full" disabled={isBusy || !commentForm.body.trim()} onClick={submitComment}>
                <MessageSquarePlus className="mr-2 h-4 w-4" />
                {copy("admin:auto.reviewWorkspace.addComment")}
              </Button>
            </div>
          )}
        </aside>
      </div>

      {/*
        整页只有这一个意见线程 Sheet：换意见时它不卸载，只换 findingId，
        线程面板内部按 id 重挂载，于是同一个 Sheet 里换成新那条的历史与草稿。
      */}
      <Sheet
        open={openThreadComment !== null}
        onOpenChange={(next) => {
          if (!next) closeFindingThread();
        }}
      >
        <SheetContent side="right" className="sm:max-w-[520px]">
          <SheetHeader className="pr-10">
            <SheetTitle>{copy("admin:auto.reviewWorkspace.reviewCommentDiscussion")}</SheetTitle>
            <SheetDescription>
              {copy("admin:auto.reviewWorkspace.talkWithTheAuthorAboutThisSingleReviewComment")}
            </SheetDescription>
          </SheetHeader>
          {openThreadComment && activeSelectedId !== null && (
            <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 pb-4">
              <div className="rounded-md border border-border bg-muted/30 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className={findingSeverityClass(openThreadComment.severity)}>
                    {findingSeverityLabel(openThreadComment.severity)}
                  </Badge>
                  <span className="text-xs text-muted-foreground">
                    {findingTargetAreaLabel(openThreadComment.target_area)}
                    {openThreadComment.target_ref ? ` · ${openThreadComment.target_ref}` : ""}
                  </span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm">{openThreadComment.body}</p>
              </div>
              <ReviewFindingThreadPanel
                submissionId={activeSelectedId}
                findingId={openThreadComment.id}
                audience="reviewer"
                onMessageSent={invalidateFindingThread}
              />
            </div>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}
