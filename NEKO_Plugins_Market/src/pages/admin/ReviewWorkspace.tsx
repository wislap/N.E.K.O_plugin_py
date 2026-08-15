import { copy } from "../../i18n/index.js";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  CheckCircle2,
  CircleDot,
  CircleUserRound,
  ExternalLink,
  GitBranch,
  MessageSquarePlus,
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
import { ReviewTimeline } from "@/components/review/ReviewTimeline";
import { SubmissionConversationPanel } from "@/components/conversations/SubmissionConversationPanel";
import type { ReviewComment, ReviewCommentPayload, ReviewOperations, ReviewSubmission } from "@/services/adminApi";
import { notifySuccess, reportError } from "@/lib/error-reporting";
import {
  filterReviewQueue,
  reviewQueueBucket,
  reviewQueueBucketPresentation,
  reviewProgressPresentation,
  reviewSubmissionStatusLabel,
  reviewSubmissionWaitLabel,
  type ReviewQueueFilter,
} from "@/admin/reviewWorkspacePresentation";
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
  useReviewOperations,
  useReviewMutations,
  useReviewSubmission,
  useReviewSubmissions,
  useReviewTimeline
} from "@/admin/reviewQueries";

const SELECTED_SUBMISSION_STORAGE_KEY = "neko.admin.review.selectedSubmissionId";

const severityOptions: Array<{ value: ReviewComment["severity"]; label: string }> = [
  { value: "critical", label: "Critical" },
  { value: "major", label: "Major" },
  { value: "minor", label: "Minor" },
  { value: "nitpick", label: "Nitpick" }
];

function areaOptions(): Array<{ value: ReviewComment["target_area"]; label: string }> {
  return [
    { value: "ownership", label: copy("admin:auto.reviewWorkspace.ownership") },
    { value: "metadata", label: copy("admin:auto.reviewWorkspace.metadata") },
    { value: "code", label: copy("admin:auto.reviewWorkspace.code") },
    { value: "security", label: copy("admin:auto.reviewWorkspace.safety") },
    { value: "packaging", label: copy("admin:auto.reviewWorkspace.pack") },
    { value: "license", label: copy("admin:auto.reviewWorkspace.protocol") },
    { value: "docs", label: copy("admin:auto.reviewWorkspace.document") },
    { value: "release", label: copy("admin:auto.reviewWorkspace.release") },
    { value: "other", label: copy("admin:auto.reviewWorkspace.other") }
  ];
}

function severityClass(severity: ReviewComment["severity"]) {
  if (severity === "critical") return "border-red-500/30 bg-red-500/10 text-red-300";
  if (severity === "major") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  if (severity === "minor") return "border-blue-500/30 bg-blue-500/10 text-blue-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

function progressToneClass(tone: ReturnType<typeof reviewProgressPresentation>["tone"]) {
  if (tone === "danger") return "border-red-500/30 bg-red-500/10";
  if (tone === "warning") return "border-orange-500/30 bg-orange-500/10";
  if (tone === "success") return "border-emerald-500/30 bg-emerald-500/10";
  if (tone === "info") return "border-blue-500/30 bg-blue-500/10";
  return "border-border bg-muted/30";
}

function queueBadgeClass(tone: ReturnType<typeof reviewQueueBucketPresentation>["tone"]) {
  if (tone === "warning") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  if (tone === "info") return "border-blue-500/30 bg-blue-500/10 text-blue-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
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
        {submission.review_counts.critical > 0 && <span className="text-red-300">Critical {submission.review_counts.critical}</span>}
        {submission.review_counts.major > 0 && <span className="text-orange-300">Major {submission.review_counts.major}</span>}
      </div>
    </button>
  );
}

export default function ReviewWorkspace() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const linkedSubmissionId = linkedReviewSubmissionId(searchParams.get("submission"));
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
  const activeSelectedId = linkedSubmissionId ?? activeReviewSubmissionId(
    selectedId,
    visibleSubmissions.map((submission) => submission.id),
  );
  const detailQuery = useReviewSubmission(activeSelectedId);
  const timelineQuery = useReviewTimeline(activeSelectedId);
  const { refetch: refetchTimeline } = timelineQuery;
  const loadedDetail = detailQuery.data ?? null;
  const detail = loadedDetail?.status === "submitted" || loadedDetail?.status === "in_review"
    ? loadedDetail
    : null;
  const mutations = useReviewMutations(activeSelectedId);
  const approvalGateQuery = useReviewApprovalGate(activeSelectedId);
  const { refetch: refetchApprovalGate } = approvalGateQuery;
  const approvalGate = approvalGateQuery.data;
  const humanReview = approvalGate?.human_review ?? detail?.review_counts;

  const referencedCase = detail?.review_cases.find(
    (item) => item.id === detail.current_review_case_id,
  ) ?? null;
  const currentCase = referencedCase?.status === "open"
    ? referencedCase
    : detail?.review_cases.find((item) => item.status === "open") ?? null;
  const displayedCase = currentCase ?? referencedCase;
  const comments = displayedCase?.comments ?? [];
  const snapshot = detail?.current_snapshot;
  const evidenceQuery = useReviewEvidence(activeSelectedId, snapshot?.id ?? null);
  const findingDiffQuery = useReviewFindingDiff(activeSelectedId, snapshot?.id ?? null);
  const { refetch: refetchFindingDiff } = findingDiffQuery;
  const { refetch: refetchEvidence } = evidenceQuery;
  const checkMatrixQuery = useReviewCheckMatrix(activeSelectedId, snapshot?.id ?? null);
  const matrixChecks = checkMatrixQuery.data?.checks ?? [];
  const selectedProgress = reviewProgressPresentation({
    progress: detail?.review_progress,
    matrixChecks,
  });
  const canStartReviewFromStatus = detail?.status === "submitted" && (
    detail.review_progress?.phase === "awaiting_human"
    || detail.review_progress?.phase === "degraded_review"
    || (!detail.review_progress && matrixChecks.length > 0 &&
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

  useEffect(() => {
    if (linkedSubmissionId === null || loadedDetail?.id !== linkedSubmissionId) return;
    if (loadedDetail.status === "closed") {
      navigate("/admin/review/archive", { replace: true });
    } else if (loadedDetail.status === "draft") {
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
      activeSelectedId && snapshot?.id ? evidenceQuery.refetch() : Promise.resolve(),
      activeSelectedId && snapshot?.id ? findingDiffQuery.refetch() : Promise.resolve(),
      activeSelectedId && snapshot?.id ? checkMatrixQuery.refetch() : Promise.resolve(),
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

  const selectSubmission = (submissionId: number) => {
    clearLinkedSubmission();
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

  return (
    <div className="flex h-[calc(100vh-8rem)] min-h-[680px] flex-col gap-4">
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

      <div className="grid min-h-0 flex-1 grid-cols-[320px_minmax(0,1fr)_360px] gap-4">
        <aside className="flex min-h-0 flex-col rounded-lg border bg-card">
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
                ["reviewer", copy("admin:auto.dashboard.pendingReview"), queueCounts.reviewer],
                ["author", copy("admin:auto.reviewWorkspacePresentation.waitingForAuthor"), queueCounts.author],
                ["system", copy("admin:auto.reviewWorkspacePresentation.theSystemIsProcessing"), queueCounts.system],
                ["all", copy("admin:auto.reviewWorkspace.allInProgress"), allOpenCount],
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

        <section className="min-h-0 overflow-y-auto rounded-lg border bg-card">
          {!detail && detailQuery.isLoading && (
            <div className="space-y-4 p-5">
              <Skeleton className="h-8 w-64" />
              <Skeleton className="h-40 w-full" />
              <Skeleton className="h-32 w-full" />
            </div>
          )}
          {!detail && !detailQuery.isLoading && (
            <div className="flex h-full items-center justify-center text-muted-foreground">
              {copy("admin:auto.reviewWorkspace.pleaseSelectAReviewRequest")}
            </div>
          )}
          {detail && (
            <div className="space-y-4 p-5">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <h3 className="truncate text-xl font-semibold">{snapshot?.plugin_name ?? copy("admin:auto.reviewArchive.submitValue", { value1: detail.id })}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{snapshot?.short_description ?? copy("admin:auto.reviewWorkspace.noProfileYet")}</p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {copy("admin:auto.reviewWorkspace.contributor")} {detail.author_name ?? copy("admin:auto.reviewWorkspace.userValue", { value1: detail.author_id })}
                    {" · "}
                    {reviewSubmissionWaitLabel(detail.submitted_at ?? detail.created_at)}
                  </p>
                </div>
                <Badge variant="outline">{reviewSubmissionStatusLabel(detail.status)}</Badge>
              </div>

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
                  {selectedProgress.actionLabel && canStartReviewFromStatus && detail && (
                    <Button
                      className="shrink-0"
                      disabled={isBusy}
                      onClick={() => runAction(
                        () => mutations.startReview.mutateAsync({ submissionId: detail.id }),
                        copy("admin:auto.reviewWorkspace.manualReviewHasBeenTakenOver"),
                      )}
                    >
                      <Timer className="mr-2 h-4 w-4" />
                      {selectedProgress.actionLabel}
                    </Button>
                  )}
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
                  <div className="grid gap-3 md:grid-cols-2">
                    <div>
                      <Label className="text-muted-foreground">{copy("admin:auto.reviewWorkspace.storehouse")}</Label>
                      <div className="mt-1 truncate">{snapshot?.repo_owner}/{snapshot?.repo_name}</div>
                    </div>
                    <div>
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
                    key={detail.id}
                    submissionId={detail.id}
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
                    <div className="text-xs text-muted-foreground">Critical</div>
                    <div className="text-2xl font-semibold text-red-300">{humanReview?.critical ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">Major</div>
                    <div className="text-2xl font-semibold text-orange-300">{humanReview?.major ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">Minor</div>
                    <div className="text-2xl font-semibold">{humanReview?.minor ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">Nitpick</div>
                    <div className="text-2xl font-semibold">{humanReview?.nitpick ?? 0}</div>
                  </div>
                  <div className="rounded-md border p-3">
                    <div className="text-xs text-muted-foreground">{copy("admin:auto.reviewWorkspace.unresolved")}</div>
                    <div className="text-2xl font-semibold">{humanReview?.unresolved ?? 0}</div>
                  </div>
                </CardContent>
              </Card>

              <div className="flex flex-wrap gap-2">
                {detail.status === "submitted" && (
                  <Button
                    disabled={isBusy}
                    onClick={() => runAction(() => mutations.startReview.mutateAsync({ submissionId: detail.id }), copy("admin:auto.reviewWorkspace.manualReviewHasBeenTakenOver"))}
                  >
                    <Timer className="mr-2 h-4 w-4" />
                    {copy("admin:auto.reviewWorkspace.takeOverManualReview")}
                  </Button>
                )}
                {currentCase && (
                  <>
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
                  </>
                )}
              </div>
              {currentCase && (
                <Textarea
                  value={decisionSummary}
                  onChange={(event) => setDecisionSummary(event.target.value)}
                  placeholder={copy("admin:auto.reviewWorkspace.summaryOfAuditConclusions")}
                  rows={3}
                />
              )}
            </div>
          )}
        </section>

        <aside className="flex min-h-0 flex-col rounded-lg border bg-card">
          <div className="border-b p-4">
            <h3 className="font-semibold">{copy("admin:auto.reviewWorkspace.manualReviewComments")}</h3>
            <p className="text-sm text-muted-foreground">{copy("admin:auto.reviewWorkspace.markIssuesBySeverityAndUnblockThemAfter")}</p>
          </div>
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
            {!displayedCase && (
              <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                {copy("admin:auto.reviewWorkspace.youCanAddCommentsAfterTakingOverManual")}
              </div>
            )}
            {comments.map((comment) => (
              <Card key={comment.id}>
                <CardHeader className="space-y-2 pb-2">
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant="outline" className={severityClass(comment.severity)}>
                      {comment.severity}
                    </Badge>
                    <Badge variant={comment.is_resolved ? "secondary" : "outline"}>
                      {comment.is_resolved ? copy("admin:auto.reviewWorkspace.resolved") : copy("admin:auto.reviewWorkspace.unresolved")}
                    </Badge>
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {comment.target_area}{comment.target_ref ? ` · ${comment.target_ref}` : ""}
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="whitespace-pre-wrap text-sm">{comment.body}</p>
                  {currentCase && (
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
                    {severityOptions.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
                  </SelectContent>
                </Select>
                <Select
                  value={commentForm.target_area}
                  onValueChange={(value) => setCommentForm((current) => ({ ...current, target_area: value as ReviewComment["target_area"] }))}
                >
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {areaOptions().map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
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
    </div>
  );
}
