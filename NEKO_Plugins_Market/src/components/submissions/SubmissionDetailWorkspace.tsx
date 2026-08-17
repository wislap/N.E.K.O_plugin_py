import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime as formatLocalizedDateTime } from "../../i18n/format.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  CircleDot,
  Clock3,
  Copy,
  ExternalLink,
  FileCode2,
  GitBranch,
  GitCommitHorizontal,
  Github,
  History,
  ListChecks,
  MessageSquareText,
  RefreshCw,
  Search,
  Trash2,
  UserRound,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ReviewFindingDiffPanel } from "@/components/review/ReviewFindingDiffPanel";
import { ReviewFindingThreadPanel } from "@/components/review/ReviewFindingThreadPanel";
import { VerificationDiagnosticGuide } from "@/components/review/VerificationDiagnosticGuide";
import { SubmissionConversationPanel } from "@/components/conversations/SubmissionConversationPanel";
import {
  getErrorMessage,
  notifySuccess,
  normalizeError,
  reportError,
} from "@/lib/error-reporting";
import {
  filterSubmissionActivityGroups,
  filterSubmissionChecks,
  filterSubmissionFeedback,
  mergeSubmissionActivityGroups,
  type SubmissionActivityPreset,
  type SubmissionFeedbackMode,
  validateSubmissionRevisionDraft,
} from "@/lib/submission-workspace-presentation";
import {
  reviewSeverityClass,
  reviewSeverityLabel,
  type ReviewSeverity,
} from "@/lib/review-severity";
import {
  formatReviewTimelineOccurredAt,
  presentReviewTimelineItem,
} from "@/lib/review-timeline-presentation";
import {
  latestSubmissionFindings,
  presentSubmissionReviewProgress,
  presentVerificationCheck,
  visibleAuthorReviewActions,
} from "@/lib/submission-review-presentation";
import { submissionWaitLabel } from "@/lib/submission-wait";
import {
  submissionsApi,
  type PluginSubmission,
  type SubmissionReviewCheck,
  type SubmissionWorkspace,
  type SubmissionWorkspaceFeedbackItem,
} from "@/services/submissions";

export type WorkspaceSection =
  "overview" | "checks" | "feedback" | "messages" | "revisions" | "activity";

interface SubmissionDetailWorkspaceProps {
  submissionId: number | null;
  fallbackSubmission?: PluginSubmission | null;
  /**
   * 通知深链带来的初始分区。缺省时沿用 `overview`；调用方负责校验取值合法性并
   * 把非法取值回落成 `overview`，本组件不再二次校验。
   */
  initialSection?: WorkspaceSection;
  /**
   * 通知深链带来的初始选中意见（审核意见 id）。缺省或 `null` 表示不预选。
   * 命中当前投稿时作为审核意见分区的初始选中项；落空时打开审核意见分区、保持
   * 无选中并提示该意见不可访问。
   */
  initialFindingId?: number | null;
  onOpenChange: (open: boolean) => void;
  onSubmissionChanged: () => void;
}

/**
 * 严重程度的标签与样式类改由 `@/lib/review-severity` 提供（R3.7）：同一条意见
 * 在审核员侧与作者侧必须是同一个词。这里刻意保留「返回 record」的形态而不把调
 * 用点改成直接调那两个函数——调用点一行不动，才好证明作者侧零可见变化。函数形
 * 态同样保留：`copy()` 依赖运行时 locale，不能在模块作用域求值。
 */
function severityMeta(): Record<
  SubmissionWorkspaceFeedbackItem["severity"],
  { label: string; className: string }
> {
  const meta = (severity: ReviewSeverity) => ({
    label: reviewSeverityLabel(severity),
    className: reviewSeverityClass(severity),
  });
  return {
    critical: meta("critical"),
    major: meta("major"),
    minor: meta("minor"),
    nitpick: meta("nitpick"),
  };
}

function targetAreaLabels(): Record<
  SubmissionWorkspaceFeedbackItem["target_area"],
  string
> {
  return {
  ownership: copy("submission:auto.submissionDetailWorkspace.ownership"),
  metadata: copy("submission:auto.submissionDetailWorkspace.metadata"),
  code: copy("submission:auto.submissionDetailWorkspace.code"),
  security: copy("submission:auto.submissionDetailWorkspace.safety"),
  packaging: copy("submission:auto.submissionDetailWorkspace.pack"),
  license: copy("submission:auto.submissionDetailWorkspace.protocol"),
  docs: copy("submission:auto.submissionDetailWorkspace.document"),
  release: copy("submission:auto.submissionDetailWorkspace.release"),
  other: copy("submission:auto.submissionDetailWorkspace.other"),
  };
}

function feedbackDispositionMeta(): Record<
  SubmissionWorkspaceFeedbackItem["disposition"],
  { label: string; className: string }
> {
  return {
  current_action: {
    label: copy("submission:auto.submissionDetailWorkspace.currentlyPending"),
    className: "border-rose-500/30 bg-rose-500/10 text-rose-300",
  },
  awaiting_recheck: {
    label: copy("submission:auto.submissionDetailWorkspace.submittedPendingReview"),
    className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
  },
  resolved: {
    label: copy("submission:auto.submissionDetailWorkspace.resolved"),
    className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  },
  historical: {
    label: copy("submission:auto.submissionDetailWorkspace.history"),
    className: "border-slate-500/30 bg-slate-500/10 text-slate-300",
  },
  };
}

function formatDateTime(value?: string | null) {
  if (!value) return "-";
  return formatLocalizedDateTime(value, currentLocale(), { second: undefined });
}

function statusLabel(submission?: PluginSubmission | null) {
  if (!submission) return copy("submission:auto.submissionDetailWorkspace.loading");
  if (submission.status === "closed") {
    if (submission.decision === "approved") return copy("submission:auto.submissionDetailWorkspace.passed");
    if (submission.decision === "rejected") return copy("submission:auto.submissionDetailWorkspace.failed");
    return copy("submission:auto.submissionDetailWorkspace.closed");
  }
  if (submission.status === "in_review") return copy("submission:auto.submissionDetailWorkspace.inReviewProcess");
  if (submission.status === "draft") return copy("submission:auto.submissionDetailWorkspace.draft");
  return copy("submission:auto.submissionDetailWorkspace.submitted");
}

function decisionLabel(value?: PluginSubmission["decision"] | null) {
  if (value === "approved") return copy("submission:auto.submissionDetailWorkspace.passed");
  if (value === "rejected") return copy("submission:auto.submissionDetailWorkspace.failed");
  if (value === "canceled") return copy("submission:auto.submissionDetailWorkspace.withdrawn");
  if (value === "superseded") return copy("submission:auto.submissionDetailWorkspace.hasBeenReplacedByANewApplication");
  return copy("submission:auto.submissionDetailWorkspace.noConclusionYet");
}

function checkTone(check: SubmissionReviewCheck) {
  if (check.conclusion === "passed" || check.conclusion === "waived")
    return "text-emerald-300";
  if (check.conclusion === "failed") return "text-rose-300";
  if (check.conclusion === "error" || check.conclusion === "stale")
    return "text-amber-200";
  return "text-blue-300";
}

async function copyText(value: string, successMessage: string) {
  try {
    await navigator.clipboard.writeText(value);
    notifySuccess(successMessage);
  } catch (error) {
    reportError(error, {
      title: copy("submission:auto.submissionDetailWorkspace.copyingRepairContextFailed"),
      severity: "warn",
      context: {
        module: "submissionDetailWorkspace",
        action: "copyCodingAgentContext",
      },
    });
  }
}

function codingAgentContext(
  workspace: SubmissionWorkspace,
  check: SubmissionReviewCheck,
) {
  const presentation = presentVerificationCheck({
    ...check,
  });
  const run = workspace.automated_review.evidence?.runs
    .filter((item) => item.check_id === check.check_id)
    .sort(
      (left, right) =>
        right.completed_at.localeCompare(left.completed_at) ||
        right.id - left.id,
    )[0];
  return [
    copy("submission:auto.submissionDetailWorkspace.pluginValue", { value1: workspace.submission.current_snapshot?.plugin_name ?? "-" }),
    copy("submission:auto.submissionDetailWorkspace.warehouseValue", { value1: workspace.submission.current_snapshot?.repo_url ?? "-" }),
    `Commit：${workspace.submission.current_snapshot?.resolved_commit ?? "-"}`,
    copy("submission:auto.submissionDetailWorkspace.checkValue", { value1: check.label }),
    copy("submission:auto.submissionDetailWorkspace.diagnosisValue", { value1: check.diagnostic_message ?? copy("submission:auto.submissionDetailWorkspace.viewStructuredIssue") }),
    ...presentation.actionSteps.map(
      (step, index) => copy("submission:auto.submissionDetailWorkspace.processingStepsValueValue", { value1: index + 1, value2: step }),
    ),
    ...(run?.findings ?? []).map(
      (finding) =>
        `${finding.target_path ?? "-"}${finding.start_line ? `:${finding.start_line}` : ""} ` +
        `${finding.tool}/${finding.rule_id ?? "-"} ${finding.message}`,
    ),
    copy("submission:auto.submissionDetailWorkspace.goalRunLocalCheckAfterRepairPushNew"),
  ].join("\n");
}

function WorkspaceFact({
  label,
  value,
  mono = false,
  copyable = false,
}: {
  label: string;
  value?: string | null;
  mono?: boolean;
  copyable?: boolean;
}) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 flex min-w-0 items-start gap-2">
        <div
          className={`min-w-0 flex-1 break-all text-sm text-slate-200 ${mono ? "font-mono" : ""}`}
        >
          {value || "-"}
        </div>
        {copyable && value && (
          <button
            type="button"
            onClick={() => void copyText(value, copy("submission:auto.submissionDetailWorkspace.copiedValue", { value1: label }))}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-slate-500 transition-colors hover:bg-slate-800 hover:text-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60"
            aria-label={copy("submission:auto.submissionDetailWorkspace.copyValue", { value1: label })}
            title={copy("submission:auto.submissionDetailWorkspace.copyValue", { value1: label })}
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}

export function SubmissionDetailWorkspace({
  submissionId,
  fallbackSubmission,
  initialSection,
  initialFindingId,
  onOpenChange,
  onSubmissionChanged,
}: SubmissionDetailWorkspaceProps) {
  /**
   * 深链意图：从 props 纯推导，只用于下面几个 state 的初值与挂载时的一次性
   * 消费，不参与后续渲染。
   */
  const deepLinkIntent =
    initialSection || initialFindingId != null
      ? {
          // 带 finding 参数就意味着要落到某条意见上，分区固定为审核意见——意见
          // 不可访问时也停在这个分区（R11.10）。
          section:
            initialFindingId != null
              ? ("feedback" as const)
              : (initialSection ?? ("overview" as const)),
          findingId: initialFindingId ?? null,
        }
      : null;
  /**
   * 只保留挂载那一刻的深链意图，并在打开投稿时一次性取走。之后无论父组件是否
   * 继续传同样的 props，都不会再改分区或选中项，用户手动切分区、手动选意见的
   * 结果不会被覆盖回去。
   */
  const deepLinkRef = useRef(deepLinkIntent);
  const [workspace, setWorkspace] = useState<SubmissionWorkspace | null>(null);
  const [section, setSection] = useState<WorkspaceSection>(
    deepLinkIntent?.section ?? "overview",
  );
  const [deepLinkFindingId, setDeepLinkFindingId] = useState<number | null>(
    deepLinkIntent?.findingId ?? null,
  );
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [requestingCheck, setRequestingCheck] = useState<string | null>(null);
  const [submittingDraft, setSubmittingDraft] = useState(false);
  const [withdrawOpen, setWithdrawOpen] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const [loadingOlderActivity, setLoadingOlderActivity] = useState(false);
  const requestGeneration = useRef(0);
  const mobileNavRef = useRef<HTMLDivElement>(null);

  const loadWorkspace = useCallback(async (id: number, silent = false) => {
    const generation = ++requestGeneration.current;
    if (silent) setRefreshing(true);
    else setLoading(true);
    setError("");
    try {
      const result = await submissionsApi.workspace(id);
      if (requestGeneration.current !== generation) return;
      setWorkspace(result);
    } catch (loadError) {
      if (requestGeneration.current !== generation) return;
      setError(getErrorMessage(loadError, copy("submission:auto.submissionDetailWorkspace.applicationWorkbenchFailedToLoad")));
      reportError(loadError, {
        title: copy("submission:auto.submissionDetailWorkspace.applicationWorkbenchFailedToLoad"),
        context: {
          module: "submissionDetailWorkspace",
          action: "load",
          submissionId: id,
        },
      });
    } finally {
      if (requestGeneration.current === generation) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!submissionId) {
      requestGeneration.current += 1;
      return;
    }
    const timer = window.setTimeout(() => {
      setWorkspace(null);
      // 打开投稿时取走深链意图，只用一次：换投稿或用户自己操作后一律回到默认。
      const deepLink = deepLinkRef.current;
      deepLinkRef.current = null;
      setSection(deepLink?.section ?? "overview");
      setDeepLinkFindingId(deepLink?.findingId ?? null);
      void loadWorkspace(submissionId);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [loadWorkspace, submissionId]);

  /**
   * 用户手动切分区：同时放弃深链的初始选中意见。否则离开审核意见分区再回来时，
   * 该分区重新挂载会把选中项又覆盖成通知里的那一条。
   */
  const navigateToSection = useCallback((next: WorkspaceSection) => {
    setDeepLinkFindingId(null);
    setSection(next);
  }, []);

  useEffect(() => {
    const activeItem = mobileNavRef.current?.querySelector<HTMLElement>(
      `[data-workspace-section="${section}"]`,
    );
    activeItem?.scrollIntoView({
      behavior: "smooth",
      block: "nearest",
      inline: "center",
    });
  }, [section]);

  const checks = workspace?.automated_review.matrix?.checks ?? [];

  const loadOlderActivity = useCallback(async () => {
    if (
      !submissionId ||
      !workspace?.activity.has_more ||
      !workspace.activity.next_cursor ||
      loadingOlderActivity
    )
      return;
    setLoadingOlderActivity(true);
    try {
      const older = await submissionsApi.workspace(
        submissionId,
        workspace.activity.next_cursor,
      );
      setWorkspace((current) => {
        if (!current || current.submission.id !== older.submission.id)
          return current;
        const groups = mergeSubmissionActivityGroups(
          current.activity.groups,
          older.activity.groups,
        );
        return {
          ...current,
          activity: {
            ...older.activity,
            raw_count: groups.reduce((sum, group) => sum + group.raw_count, 0),
            groups,
          },
        };
      });
    } catch (loadError) {
      reportError(loadError, {
        title: copy("submission:auto.submissionDetailWorkspace.failedToLoadEarlierActivityRecords"),
        context: {
          module: "submissionDetailWorkspace",
          action: "loadOlderActivity",
          submissionId,
        },
      });
    } finally {
      setLoadingOlderActivity(false);
    }
  }, [loadingOlderActivity, submissionId, workspace]);
  const hasActiveCheck = checks.some(
    (check) =>
      check.execution_state === "queued" || check.execution_state === "running",
  );
  useEffect(() => {
    const snapshotId = workspace?.submission.current_snapshot?.id;
    if (!submissionId || !snapshotId || !hasActiveCheck) return;
    let polling = false;
    const pollCheckMatrix = async () => {
      if (polling) return;
      polling = true;
      try {
        const matrix = await submissionsApi.checkMatrix(
          submissionId,
          snapshotId,
        );
        setWorkspace((current) =>
          current?.submission.id === submissionId &&
          current.submission.current_snapshot?.id === snapshotId
            ? {
                ...current,
                automated_review: {
                  ...current.automated_review,
                  matrix,
                },
              }
            : current,
        );
        const stillActive = matrix.checks.some(
          (check) =>
            check.execution_state === "queued" ||
            check.execution_state === "running",
        );
        if (!stillActive) {
          window.clearInterval(timer);
          await loadWorkspace(submissionId, true);
        }
      } catch (pollError) {
        reportError(pollError, {
          title: copy("submission:auto.submissionDetailWorkspace.automaticCheckStatusRefreshFailed"),
          severity: "warn",
          context: {
            module: "submissionDetailWorkspace",
            action: "pollCheckMatrix",
            submissionId,
            snapshotId,
          },
        });
      } finally {
        polling = false;
      }
    };
    const timer = window.setInterval(() => void pollCheckMatrix(), 3000);
    return () => window.clearInterval(timer);
  }, [
    hasActiveCheck,
    loadWorkspace,
    submissionId,
    workspace?.submission.current_snapshot?.id,
  ]);

  const submission = workspace?.submission ?? fallbackSubmission ?? null;
  const snapshot = submission?.current_snapshot ?? null;
  const findings = latestSubmissionFindings(
    workspace?.automated_review.evidence?.runs ?? [],
  );
  const progress = submission?.review_progress
    ? presentSubmissionReviewProgress({
        ...submission.review_progress,
        findings,
        diagnostic_code: checks.find(
          (check) => check.check_id === "plugin.verify",
        )?.diagnostic_code,
      })
    : null;
  const open = submissionId !== null;
  const automaticFailed = checks.filter(
    (check) => check.conclusion === "failed",
  ).length;
  const nav = [
    { key: "overview" as const, label: copy("submission:auto.submissionDetailWorkspace.overview"), icon: CircleDot },
    {
      key: "checks" as const,
      label: copy("submission:auto.submissionDetailWorkspace.automaticCheck"),
      icon: ListChecks,
      badge: automaticFailed || (checks.length ? copy("submission:auto.submissionDetailWorkspace.pass") : "-"),
    },
    {
      key: "feedback" as const,
      label: copy("submission:auto.submissionDetailWorkspace.reviewComments"),
      icon: MessageSquareText,
      badge: workspace?.overview.current_feedback_action_count ?? 0,
    },
    {
      key: "messages" as const,
      label: copy("catalog:auto.reviewConversation.title"),
      icon: MessageSquareText,
    },
    {
      key: "revisions" as const,
      label: copy("submission:auto.submissionDetailWorkspace.versionUpdate"),
      icon: GitBranch,
      badge: workspace?.revisions.length ?? 0,
    },
    {
      key: "activity" as const,
      label: copy("submission:auto.submissionDetailWorkspace.activityRecord"),
      icon: History,
      badge:
        workspace?.activity.groups.filter(
          (group) => group.importance === "important",
        ).length ?? 0,
    },
  ];

  async function requestVerification(check: SubmissionReviewCheck) {
    if (!submissionId || !snapshot) return;
    setRequestingCheck(check.check_id);
    try {
      await submissionsApi.enqueueCheck(submissionId, snapshot.id, check.check_id);
      await loadWorkspace(submissionId, true);
      notifySuccess(copy("submission:auto.submissionDetailWorkspace.requestedToRereadVerificationStatus"));
    } catch (requestError) {
      setError(getErrorMessage(requestError, copy("submission:auto.submissionDetailWorkspace.failedToReadGithubVerificationStatus")));
      reportError(requestError, {
        title: copy("submission:auto.submissionDetailWorkspace.failedToReadGithubVerificationStatus"),
        context: {
          module: "submissionDetailWorkspace",
          action: "readVerification",
          submissionId,
        },
      });
    } finally {
      setRequestingCheck(null);
    }
  }

  async function withdrawSubmission() {
    if (!submissionId) return;
    setWithdrawing(true);
    try {
      const withdrawnSubmission = await submissionsApi.withdraw(
        submissionId,
        copy("submission:auto.submissionDetailWorkspace.contributorWithdrawsFromApplicationWorkbench"),
      );
      setWorkspace((current) =>
        current?.submission.id === withdrawnSubmission.id
          ? { ...current, submission: withdrawnSubmission }
          : current,
      );
      onSubmissionChanged();
      setWithdrawOpen(false);
      notifySuccess(copy("submission:auto.submissionDetailWorkspace.applicationHasBeenWithdrawn"));
      void loadWorkspace(submissionId, true);
    } catch (withdrawError) {
      setError(getErrorMessage(withdrawError, copy("submission:auto.submissionDetailWorkspace.failedToWithdrawApplication")));
      reportError(withdrawError, {
        title: copy("submission:auto.submissionDetailWorkspace.failedToWithdrawPlugInApplication"),
        context: {
          module: "submissionDetailWorkspace",
          action: "withdraw",
          submissionId,
        },
      });
    } finally {
      setWithdrawing(false);
    }
  }

  async function submitDraft() {
    if (!submissionId || submittingDraft) return;
    setSubmittingDraft(true);
    setError("");
    try {
      await submissionsApi.submit(submissionId);
      await loadWorkspace(submissionId, true);
      onSubmissionChanged();
      notifySuccess(copy("submission:auto.submissionDetailWorkspace.draftSubmittedForReview"));
    } catch (submitError) {
      setError(getErrorMessage(submitError, copy("submission:auto.submissionDetailWorkspace.draftSubmissionFailed")));
      reportError(submitError, {
        title: copy("submission:auto.submissionDetailWorkspace.draftSubmissionFailed"),
        context: {
          module: "submissionDetailWorkspace",
          action: "submitDraft",
          submissionId,
        },
      });
    } finally {
      setSubmittingDraft(false);
    }
  }

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="h-[90vh] max-h-[900px] w-[96vw] overflow-hidden border-slate-800 bg-[#10101b] p-0 text-slate-100 sm:max-w-[1480px] [&>button]:right-3 [&>button]:top-3 [&>button]:flex [&>button]:size-9 [&>button]:items-center [&>button]:justify-center">
          <DialogHeader className="sr-only">
            <DialogTitle>{snapshot?.plugin_name ?? copy("submission:auto.submissionDetailWorkspace.applicationDetails")}</DialogTitle>
            <DialogDescription>{copy("submission:auto.submissionDetailWorkspace.plugInSubmissionReviewWorkbench")}</DialogDescription>
          </DialogHeader>
          <div className="flex h-full min-h-0 min-w-0 overflow-hidden">
            <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-800 bg-[#151524] md:flex">
              <div className="border-b border-slate-800 p-5">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-400/10 text-blue-300">
                  <GitBranch className="h-5 w-5" />
                </div>
                <div className="mt-4 truncate text-lg font-semibold text-white">
                  {snapshot?.plugin_name ?? copy("submission:auto.submissionDetailWorkspace.applicationDetails")}
                </div>
                <div className="mt-1 font-mono text-xs text-slate-500">
                  {copy("submission:auto.submissionDetailWorkspace.apply")}{submissionId} ·{" "}
                  {copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: workspace?.overview.current_revision ?? "-" })}
                </div>
              </div>
              <nav className="space-y-1 p-3">
                {nav.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => navigateToSection(item.key)}
                      className={`flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${section === item.key ? "bg-blue-400/10 text-blue-200" : "text-slate-400 hover:bg-slate-800/60 hover:text-white"}`}
                    >
                      <Icon className="h-4 w-4" />
                      <span>{item.label}</span>
                      {item.badge !== undefined && (
                        <span className="ml-auto rounded-full bg-slate-800 px-2 py-0.5 text-[10px] text-slate-400">
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
              </nav>
              <div className="mt-auto border-t border-slate-800 p-3">
                <Button
                  variant="ghost"
                  className="w-full justify-start text-slate-400"
                  disabled={refreshing || !submissionId}
                  onClick={() =>
                    submissionId && void loadWorkspace(submissionId, true)
                  }
                >
                  <RefreshCw
                    className={`mr-2 h-4 w-4 ${refreshing ? "animate-spin" : ""}`}
                  />
                  {copy("submission:auto.submissionDetailWorkspace.refreshCurrentStatus")}
                </Button>
              </div>
            </aside>
            <div className="flex min-w-0 flex-1 flex-col">
              <header className="border-b border-slate-800 bg-[#121220] px-5 py-3 pr-14">
                <div className="flex min-w-0 flex-col items-stretch gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant="outline"
                        className="border-amber-400/30 bg-amber-400/10 text-amber-200"
                      >
                        {statusLabel(submission)}
                      </Badge>
                      <span className="text-xs text-slate-500">
                        {copy("submission:auto.submissionDetailWorkspace.apply")}{submissionId}
                      </span>
                      <Badge
                        variant="outline"
                        className="border-blue-400/20 text-blue-200"
                      >
                        {copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: workspace?.overview.current_revision ?? "-" })}
                      </Badge>
                    </div>
                    <h2 className="mt-2 break-words text-lg font-semibold text-white [overflow-wrap:anywhere]">
                      {snapshot?.plugin_name ??
                        fallbackSubmission?.current_snapshot?.plugin_name ??
                        copy("submission:auto.submissionDetailWorkspace.applicationDetails")}
                    </h2>
                  </div>
                  <div className="flex w-full max-w-full flex-wrap items-center gap-2 sm:w-auto">
                    {submission?.status === "draft" && (
                      <Button
                        size="sm"
                        disabled={submittingDraft}
                        onClick={() => void submitDraft()}
                      >
                        <CheckCircle2 className="mr-2 h-4 w-4" />
                        {submittingDraft ? copy("submission:auto.submissionDetailWorkspace.submittingDraft") : copy("submission:auto.submissionDetailWorkspace.continueToSubmitADraft")}
                      </Button>
                    )}
                    {workspace?.submission.plugin_id &&
                      workspace.submission.decision === "approved" && (
                        <Button
                          asChild
                          size="sm"
                          variant="outline"
                          className="border-slate-700"
                        >
                          <Link
                            to={`/plugin/${workspace.submission.plugin_id}`}
                          >
                            {copy("submission:auto.submissionDetailWorkspace.viewPublishedPlugins")}
                          </Link>
                        </Button>
                      )}
                    {workspace?.submission.status !== "closed" && (
                      <Button
                        size="sm"
                        variant="ghost"
                        className="text-slate-500 hover:text-rose-300"
                        onClick={() => setWithdrawOpen(true)}
                      >
                        <Trash2 className="mr-2 h-4 w-4" />
                        {copy("submission:auto.submissionDetailWorkspace.withdraw")}
                      </Button>
                    )}
                    {snapshot?.repo_url && (
                      <Button
                        asChild
                        size="sm"
                        variant="outline"
                        className="border-slate-700"
                      >
                        <a
                          href={snapshot.repo_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          <Github className="mr-2 h-4 w-4" />
                          {copy("submission:auto.submissionDetailWorkspace.storehouse")}
                          <ExternalLink className="ml-1 h-3 w-3" />
                        </a>
                      </Button>
                    )}
                  </div>
                </div>
              </header>
              <div className="relative border-b border-slate-800 md:hidden">
                <div
                  ref={mobileNavRef}
                  className="flex gap-1 overflow-x-auto px-2 pt-2 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
                >
                  {nav.map((item) => (
                    <Button
                      key={item.key}
                      data-workspace-section={item.key}
                      size="sm"
                      variant={section === item.key ? "secondary" : "ghost"}
                      onClick={() => navigateToSection(item.key)}
                    >
                      {item.label}
                      {item.badge !== undefined && (
                        <span className="ml-1 text-[10px] opacity-60">
                          {item.badge}
                        </span>
                      )}
                    </Button>
                  ))}
                </div>
                <div className="pointer-events-none absolute inset-y-0 left-0 w-5 bg-gradient-to-r from-[#10101b] to-transparent" />
                <div className="pointer-events-none absolute inset-y-0 right-0 w-10 bg-gradient-to-l from-[#10101b] to-transparent" />
                <div className="flex items-center justify-center gap-1 pb-1 pt-0.5 text-[10px] text-slate-600">
                  <ChevronRight
                    className="h-3 w-3 rotate-180"
                    aria-hidden="true"
                  />
                  {copy("submission:auto.submissionDetailWorkspace.swipeLeftOrRightToViewAllSections")}
                  <ChevronRight className="h-3 w-3" aria-hidden="true" />
                </div>
              </div>
              <main className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-4 lg:p-6">
                {error && (
                  <div className="mx-auto mb-4 max-w-6xl rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-200">
                    {error}
                  </div>
                )}
                {loading && !workspace ? (
                  <div className="flex h-full min-h-80 items-center justify-center text-slate-500">
                    <RefreshCw className="mr-3 h-5 w-5 animate-spin" />
                    {copy("submission:auto.submissionDetailWorkspace.loadingApplicationWorkbench")}
                  </div>
                ) : !workspace ? (
                  <div className="flex h-full min-h-80 flex-col items-center justify-center text-center">
                    <AlertTriangle className="h-8 w-8 text-rose-300" />
                    <p className="mt-3 text-slate-300">{copy("submission:auto.submissionDetailWorkspace.applicationDetailsCannotBeLoadedAtTheMoment")}</p>
                    {submissionId && (
                      <Button
                        variant="outline"
                        className="mt-4"
                        onClick={() => void loadWorkspace(submissionId)}
                      >
                        {copy("submission:auto.submissionDetailWorkspace.tryAgain")}
                      </Button>
                    )}
                  </div>
                ) : (
                  <div className="mx-auto min-w-0 max-w-6xl">
                    {section === "overview" && (
                      <WorkspaceOverview
                        workspace={workspace}
                        progress={progress}
                        onNavigate={navigateToSection}
                      />
                    )}
                    {section === "checks" && (
                      <WorkspaceChecks
                        workspace={workspace}
                        requestingCheck={requestingCheck}
                        onRequestCheck={requestVerification}
                      />
                    )}
                    {section === "feedback" && (
                      <WorkspaceFeedback
                        workspace={workspace}
                        initialFindingId={deepLinkFindingId}
                        onSubmitRevision={() => navigateToSection("revisions")}
                        onThreadMessageSent={async () => {
                          if (submissionId)
                            await loadWorkspace(submissionId, true);
                        }}
                      />
                    )}
                    {section === "messages" && submissionId && (
                      <SubmissionConversationPanel
                        key={`${submissionId}:${workspace.submission.status}`}
                        submissionId={submissionId}
                        admin={false}
                      />
                    )}
                    {section === "revisions" && (
                      <WorkspaceRevisions
                        key={workspace.submission.current_snapshot_id}
                        workspace={workspace}
                        onUpdated={async () => {
                          if (submissionId)
                            await loadWorkspace(submissionId, true);
                          onSubmissionChanged();
                        }}
                      />
                    )}
                    {section === "activity" && (
                      <WorkspaceActivity
                        workspace={workspace}
                        loadingOlder={loadingOlderActivity}
                        onLoadOlder={loadOlderActivity}
                      />
                    )}
                  </div>
                )}
              </main>
            </div>
          </div>
        </DialogContent>
      </Dialog>
      <AlertDialog open={withdrawOpen} onOpenChange={setWithdrawOpen}>
        <AlertDialogContent className="border-slate-800 bg-[#11111d] text-slate-100">
          <AlertDialogHeader>
            <AlertDialogTitle>{copy("submission:auto.submissionDetailWorkspace.areYouSureYouWantToWithdrawThis")}</AlertDialogTitle>
            <AlertDialogDescription className="text-slate-400">
              {copy("submission:auto.submissionDetailWorkspace.afterWithdrawalTheApplicationWillBeClosedAnd")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={withdrawing}>
              {copy("submission:auto.submissionDetailWorkspace.keepIt")}
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={withdrawing}
              onClick={(event) => {
                event.preventDefault();
                void withdrawSubmission();
              }}
              className="bg-rose-600 hover:bg-rose-500"
            >
              {withdrawing ? copy("submission:auto.submissionDetailWorkspace.withdrawing") : copy("submission:auto.submissionDetailWorkspace.confirmWithdrawal")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

/**
 * 定案时刻：优先取 `closed_at`，缺失或不可解析时回退到 `updated_at`，两者都不可用时
 * 退回渲染时刻，避免把不可解析的时间算成 NaN 时长。
 */
function concludedAt(closedAt: string | null | undefined, updatedAt: string) {
  for (const value of [closedAt, updatedAt]) {
    if (!value) continue;
    const parsed = new Date(value);
    if (!Number.isNaN(parsed.getTime())) return parsed;
  }
  return new Date();
}

function WorkspaceOverview({
  workspace,
  progress,
  onNavigate,
}: {
  workspace: SubmissionWorkspace;
  progress: ReturnType<typeof presentSubmissionReviewProgress> | null;
  onNavigate: (section: WorkspaceSection) => void;
}) {
  const submission = workspace.submission;
  const snapshot = submission.current_snapshot;
  const isDraft = submission.status === "draft";
  const isConcluded = submission.status === "closed";
  /**
   * 只有驳回才给重新提交入口：通过已经发布、撤回是作者自己关的、被新申请取代
   * 已经有后继投稿，这三种终态给这个入口都是误导。
   */
  const isRejected = isConcluded && submission.decision === "rejected";
  const waitStartedAt = submission.submitted_at ?? submission.created_at;
  const waitLabel = isDraft
    ? null
    : isConcluded
      ? copy("submission:auto.submissionDetailWorkspace.totalTimeFromSubmissionToConclusionValue", {
        value1: submissionWaitLabel(
          waitStartedAt,
          concludedAt(submission.closed_at, submission.updated_at),
        ),
      })
      : submissionWaitLabel(waitStartedAt);
  const currentFeedbackCount = workspace.overview.current_feedback_action_count;
  const {
    automaticActionCount,
    totalActionCount: actionCount,
  } = visibleAuthorReviewActions({
    progressAction: progress?.action,
    automaticActionCount: workspace.overview.automatic_action_count,
    feedbackActionCount: currentFeedbackCount,
  });
  const actionRequired = actionCount > 0;
  const awaitingRecheckCount = workspace.feedback.filter(
    (item) => item.disposition === "awaiting_recheck",
  ).length;
  const nonCurrentFeedbackCount = Math.max(
    0,
    workspace.feedback.length - currentFeedbackCount,
  );
  return (
    <div className="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1fr)_290px]">
      <div className="min-w-0 space-y-5">
        <section
          className={`min-w-0 overflow-hidden rounded-2xl border p-5 sm:p-6 ${actionRequired ? "border-amber-400/25 bg-amber-400/[0.05]" : "border-blue-400/20 bg-blue-400/[0.05]"}`}
        >
          <div
            className={`text-xs font-medium uppercase tracking-[0.2em] ${actionRequired ? "text-amber-300" : "text-blue-300"}`}
          >
            {copy("submission:auto.submissionDetailWorkspace.currentStatus")}
          </div>
          <h2 className="mt-2 text-2xl font-semibold text-white sm:text-3xl">
            {progress?.title ?? copy("submission:auto.submissionDetailWorkspace.readingReviewStatus")}
          </h2>
          <p className="mt-3 max-w-2xl text-sm leading-7 text-slate-300">
            {progress?.guidance ?? copy("submission:auto.submissionDetailWorkspace.theNextStepWillBeGivenAfterThe")}
          </p>
          {waitLabel && (
            <p className="mt-3 flex items-center gap-2 text-sm text-slate-300">
              <Clock3 className="h-4 w-4 shrink-0 text-slate-400" />
              {waitLabel}
            </p>
          )}
          <div className="mt-5 flex flex-wrap gap-2">
            {/*
              驳回态的去路排在本区块其他入口之前：作者读到「未通过」的当下，
              第一个能点的东西就是基于这次投稿再来一份。
            */}
            {isRejected && (
              <Button asChild>
                <Link to={`/upload?from=${submission.id}`}>
                  <RefreshCw className="mr-2 h-4 w-4" />
                  {copy("submission:auto.submissionDetailWorkspace.resubmitBasedOnThisSubmission")}
                </Link>
              </Button>
            )}
            {progress?.action === "submit_revision" ? (
              <Button
                className="bg-amber-400 text-slate-950 hover:bg-amber-300"
                onClick={() =>
                  onNavigate(
                    workspace.overview.automatic_action_count > 0
                      ? "checks"
                      : "feedback",
                  )
                }
              >
                <AlertTriangle className="mr-2 h-4 w-4" />
                {copy("submission:auto.submissionDetailWorkspace.seeWhatNeedsToBeDone")}
              </Button>
            ) : progress?.action === "retry_check" ? (
              <Button
                className="bg-amber-400 text-slate-950 hover:bg-amber-300"
                onClick={() => onNavigate("checks")}
              >
                <RefreshCw className="mr-2 h-4 w-4" />
                {copy("submission:auto.submissionDetailWorkspace.checkRepositoryAndRetry")}
              </Button>
            ) : (
              <Badge
                variant="outline"
                className="border-blue-400/30 bg-blue-400/10 px-3 py-2 text-blue-200"
              >
                <Clock3 className="mr-2 h-4 w-4" />
                {progress?.actorLabel ?? copy("submission:auto.submissionDetailWorkspace.waitingForStatusUpdate")}
              </Badge>
            )}
            <Button
              variant="ghost"
              className="text-slate-400"
              onClick={() => onNavigate("revisions")}
            >
              <GitCommitHorizontal className="mr-2 h-4 w-4" />
              {copy("submission:auto.submissionDetailWorkspace.viewCurrentCommits")}
            </Button>
          </div>
          {!isDraft && (
            <p className="mt-4 max-w-2xl text-xs leading-6 text-slate-400">
              {copy("submission:auto.submissionDetailWorkspace.reviewIsMaintainedByVolunteersAndUsuallyGivesFirst")}
            </p>
          )}
        </section>
        <div className="grid gap-3 sm:grid-cols-3">
          <SummaryButton
            label={copy("submission:auto.submissionDetailWorkspace.automaticCheck")}
            value={
              workspace.overview.automatic_attention_count
                ? copy("submission:auto.submissionDetailWorkspace.valueItemsNeedAttention", { value1: workspace.overview.automatic_attention_count })
                : copy("submission:auto.submissionDetailWorkspace.noBlocking")
            }
            detail={copy("submission:auto.submissionDetailWorkspace.valueChecks", { value1: workspace.automated_review.matrix?.checks.length ?? 0 })}
            icon={<Bot className="h-4 w-4" />}
            onClick={() => onNavigate("checks")}
            tone={
              workspace.overview.automatic_attention_count
                ? "warning"
                : "success"
            }
          />
          <SummaryButton
            label={copy("submission:auto.submissionDetailWorkspace.reviewComments")}
            value={
              currentFeedbackCount
                ? copy("submission:auto.submissionDetailWorkspace.valueItemsAreCurrentlyPending", { value1: currentFeedbackCount })
                : copy("submission:auto.submissionDetailWorkspace.thereIsNoCurrentToDoList")
            }
            detail={
              nonCurrentFeedbackCount
                ? copy("submission:auto.submissionDetailWorkspace.valueValueNonCurrentComments", { value1: awaitingRecheckCount ? copy("submission:auto.submissionDetailWorkspace.pendingRecheckPrefix", { count: awaitingRecheckCount }) : "", value2: nonCurrentFeedbackCount })
                : copy("submission:auto.submissionDetailWorkspace.aTotalOfValueAuditRecords", { value1: workspace.feedback.length })
            }
            icon={<MessageSquareText className="h-4 w-4" />}
            onClick={() => onNavigate("feedback")}
            tone={currentFeedbackCount ? "warning" : "neutral"}
          />
          <SummaryButton
            label={copy("submission:auto.submissionDetailWorkspace.currentVersion")}
            value={copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: workspace.overview.current_revision })}
            detail={snapshot?.resolved_commit?.slice(0, 12) ?? copy("submission:auto.submissionDetailWorkspace.unlockedCommit")}
            icon={<GitBranch className="h-4 w-4" />}
            onClick={() => onNavigate("revisions")}
            tone="neutral"
          />
        </div>
        {actionCount > 0 ? (
          <section className="rounded-xl border border-slate-800 bg-[#131320]">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <h3 className="font-medium text-white">{copy("submission:auto.submissionDetailWorkspace.needYouToDealWith")}</h3>
              <Badge
                variant="outline"
                className="border-amber-400/30 text-amber-200"
              >
                {actionCount} {copy("submission:auto.submissionDetailWorkspace.item")}
              </Badge>
            </div>
            {automaticActionCount > 0 && (
              <button
                type="button"
                onClick={() => onNavigate("checks")}
                className="flex w-full items-center gap-3 border-b border-slate-800 px-4 py-4 text-left hover:bg-slate-800/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400/60"
              >
                <FileCode2 className="h-5 w-5 text-rose-300" />
                <span className="flex-1 text-sm text-slate-200">
                  {copy("submission:auto.submissionDetailWorkspace.handleAutomaticCheckIssues")}
                </span>
                <ChevronRight className="h-4 w-4 text-slate-600" />
              </button>
            )}
            {workspace.overview.current_feedback_action_count > 0 && (
              <button
                type="button"
                onClick={() => onNavigate("feedback")}
                className="flex w-full items-center gap-3 px-4 py-4 text-left hover:bg-slate-800/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400/60"
              >
                <MessageSquareText className="h-5 w-5 text-amber-200" />
                <span className="flex-1 text-sm text-slate-200">
                  {copy("submission:auto.submissionDetailWorkspace.handleManualReviewComments")}
                </span>
                <ChevronRight className="h-4 w-4 text-slate-600" />
              </button>
            )}
          </section>
        ) : (
          <section className="rounded-xl border border-dashed border-slate-800 p-7 text-center">
            <CheckCircle2 className="mx-auto h-7 w-7 text-emerald-300" />
            <h3 className="mt-3 font-medium text-white">
              {copy("submission:auto.submissionDetailWorkspace.thereIsCurrentlyNoContentForYouTo")}
            </h3>
            <p className="mt-2 text-sm text-slate-500">
              {copy("submission:auto.submissionDetailWorkspace.afterTheStatusChangesTheOverviewWillAutomatically")}
            </p>
          </section>
        )}
      </div>
      <aside className="space-y-4">
        <section className="rounded-xl border border-slate-800 bg-[#151524] p-4">
          <div className="text-xs text-slate-500">{copy("submission:auto.submissionDetailWorkspace.whoIsCurrentlyHandlingIt")}</div>
          <div className="mt-3 flex items-center gap-2 text-sm font-medium text-slate-100">
            {actionRequired ? (
              <UserRound className="h-4 w-4 text-amber-300" />
            ) : (
              <Clock3 className="h-4 w-4 text-blue-300" />
            )}
            {actionRequired
              ? copy("submission:auto.submissionDetailWorkspace.itSYourTurn")
              : (progress?.actorLabel ?? copy("submission:auto.submissionDetailWorkspace.waitingForUpdate"))}
          </div>
          <p className="mt-2 text-xs leading-5 text-slate-500">
            {copy("submission:auto.submissionDetailWorkspace.lastValidChanges")}
            {formatDateTime(workspace.overview.last_meaningful_at)}
          </p>
        </section>
        <section className="rounded-xl border border-slate-800 bg-[#151524] p-4">
          <h3 className="mb-4 text-sm font-medium text-white">{copy("submission:auto.submissionDetailWorkspace.objectivesOfThisReview")}</h3>
          <div className="space-y-4">
            <WorkspaceFact label={copy("submission:auto.submissionDetailWorkspace.storehouse")} value={snapshot?.repo_url} copyable />
            <WorkspaceFact
              label={copy("submission:auto.submissionDetailWorkspace.branchOrTag")}
              value={snapshot?.submitted_ref}
              mono
              copyable
            />
            <WorkspaceFact
              label={copy("submission:auto.submissionDetailWorkspace.lockCommit")}
              value={snapshot?.resolved_commit}
              mono
              copyable
            />
          </div>
          {snapshot?.commit_url && (
            <a
              href={snapshot.commit_url}
              target="_blank"
              rel="noreferrer"
              className="mt-4 inline-flex items-center gap-1 text-sm text-blue-300"
            >
              {copy("submission:auto.submissionDetailWorkspace.openTheCurrentCommit")}
              <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </section>
      </aside>
    </div>
  );
}

function SummaryButton({
  label,
  value,
  detail,
  icon,
  onClick,
  tone,
}: {
  label: string;
  value: string;
  detail: string;
  icon: React.ReactNode;
  onClick: () => void;
  tone: "success" | "warning" | "neutral";
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-xl border border-slate-800 bg-[#151524] p-4 text-left hover:border-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60"
    >
      <div className="flex items-center justify-between text-xs text-slate-500">
        <span>{label}</span>
        {icon}
      </div>
      <div
        className={`mt-3 text-lg font-semibold ${tone === "success" ? "text-emerald-300" : tone === "warning" ? "text-amber-200" : "text-blue-200"}`}
      >
        {value}
      </div>
      <div className="mt-1 text-xs text-slate-500">{detail}</div>
    </button>
  );
}

function WorkspaceChecks({
  workspace,
  requestingCheck,
  onRequestCheck,
}: {
  workspace: SubmissionWorkspace;
  requestingCheck: string | null;
  onRequestCheck: (check: SubmissionReviewCheck) => Promise<void>;
}) {
  const checks = workspace.automated_review.matrix?.checks ?? [];
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"attention" | "all">("attention");
  const [selectedId, setSelectedId] = useState(
    checks.find((check) => check.conclusion !== "passed")?.check_id ??
      checks[0]?.check_id ??
      "",
  );
  const searchableChecks = checks.map((check) => ({
    ...check,
    search_text: (workspace.automated_review.evidence?.runs ?? [])
      .filter((run) => run.check_id === check.check_id)
      .flatMap((run) =>
        run.findings.map(
          (finding) =>
            `${finding.tool} ${finding.rule_id ?? ""} ${finding.target_path ?? ""} ${finding.start_line ?? ""} ${finding.message}`,
        ),
      )
      .join(" "),
  }));
  const visible = filterSubmissionChecks(searchableChecks, { mode, query });
  const selected =
    visible.find((check) => check.check_id === selectedId) ?? visible[0];
  const run = workspace.automated_review.evidence?.runs
    .filter((item) => item.check_id === selected?.check_id)
    .sort(
      (a, b) => b.completed_at.localeCompare(a.completed_at) || b.id - a.id,
    )[0];
  const presentation = selected
      ? presentVerificationCheck({
          ...selected,
        })
    : null;
  const canAuthorRefresh = Boolean(
    selected
    && presentation?.refreshAudience === "author"
    && selected.execution_state === "idle"
    && ["submitted", "in_review"].includes(workspace.submission.status),
  );
  const evidence = workspace.automated_review.evidence;
  const evidenceSourceRevision = workspace.revisions.find(
    (revision) => revision.snapshot.id === evidence?.source_snapshot_id,
  )?.snapshot.revision_number;
  const inheritsMetadataEvidence =
    evidence?.reuse_reason === "same_target_metadata_revision";
  const isReadingEvidence = checks.some(
    (check) =>
      check.execution_state === "queued" || check.execution_state === "running",
  );
  return (
    <div className="min-w-0 space-y-5">
      <section className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold text-white">{copy("submission:auto.submissionDetailWorkspace.automaticCheck")}</h2>
          <p className="mt-2 text-sm text-slate-500">
            {copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: workspace.overview.current_revision })} · commit{" "}
            {workspace.submission.current_snapshot?.resolved_commit?.slice(
              0,
              12,
            ) ?? "-"}
          </p>
        </div>
        <div className="flex gap-2">
          <Badge
            variant="outline"
            className="border-emerald-400/30 text-emerald-300"
          >
            {
              checks.filter(
                (check) =>
                  check.conclusion === "passed" ||
                  check.conclusion === "waived",
              ).length
            }{" "}
            {copy("submission:auto.submissionDetailWorkspace.pass")}
          </Badge>
          {checks.some((check) => check.conclusion === "failed") && (
            <Badge
              variant="outline"
              className="border-rose-400/30 text-rose-300"
            >
              {checks.filter((check) => check.conclusion === "failed").length}{" "}
              {copy("submission:auto.submissionDetailWorkspace.failed")}
            </Badge>
          )}
        </div>
      </section>
      {inheritsMetadataEvidence && (
        <div className="rounded-xl border border-blue-400/20 bg-blue-400/[0.05] px-4 py-3 text-sm leading-6 text-blue-100/80">
          {copy("submission:auto.submissionDetailWorkspace.theCurrentRevisionOnlyModifiesTheSubmissionInformation", {
            value1: evidenceSourceRevision
              ? copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: evidenceSourceRevision })
              : copy("submission:auto.submissionDetailWorkspace.previousCodeSnapshot"),
          })}
          {isReadingEvidence
            ? copy("submission:auto.submissionDetailWorkspace.thereIsCurrentlyANewEvidenceReadingTask")
            : copy("submission:auto.submissionDetailWorkspace.thereAreNoRepeatedChecksForThisMetadata")}
        </div>
      )}
      <div className="flex flex-wrap gap-2 rounded-xl border border-slate-800 bg-[#151524] p-3">
        <label className="flex min-w-56 flex-1 items-center gap-2 rounded-lg border border-slate-700 bg-slate-950/50 px-3 focus-within:border-blue-400/60 focus-within:ring-2 focus-within:ring-blue-400/20">
          <Search className="h-4 w-4 text-slate-600" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={copy("submission:auto.submissionDetailWorkspace.searchForATestOrDiagnosis")}
            className="h-9 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-600"
          />
        </label>
        <div className="flex rounded-lg bg-slate-950/50 p-1">
          <button
            type="button"
            onClick={() => setMode("attention")}
            className={`rounded-md px-3 py-1.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${mode === "attention" ? "bg-slate-700 text-white" : "text-slate-500"}`}
          >
            {copy("submission:auto.submissionDetailWorkspace.needAttention")}
          </button>
          <button
            type="button"
            onClick={() => setMode("all")}
            className={`rounded-md px-3 py-1.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${mode === "all" ? "bg-slate-700 text-white" : "text-slate-500"}`}
          >
            {copy("submission:auto.submissionDetailWorkspace.all")}
          </button>
        </div>
      </div>
      {checks.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-800 p-9 text-center text-sm text-slate-500">
          {copy("submission:auto.submissionDetailWorkspace.thereIsCurrentlyNoAutomaticStatusCheck")}
        </div>
      ) : (
        <div className="grid min-h-[420px] min-w-0 gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
          <div className="space-y-2">
            {visible.map((check) => {
              const checkPresentation = presentVerificationCheck({
                ...check,
              });
              return (
                <button
                  key={check.check_id}
                  type="button"
                  onClick={() => setSelectedId(check.check_id)}
                  className={`w-full rounded-xl border p-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${selected?.check_id === check.check_id ? "border-blue-400/40 bg-blue-400/[0.06]" : "border-slate-800 bg-[#151524] hover:border-slate-700"}`}
                >
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-sm font-medium text-slate-100">
                      {check.label}
                    </span>
                    <span className={`text-xs ${checkTone(check)}`}>
                      {checkPresentation.conclusionLabel}
                    </span>
                  </div>
                  <p className="mt-2 text-xs leading-5 text-slate-400">
                    {checkPresentation.summary}
                  </p>
                  <p className="mt-2 text-[11px] text-slate-600">
                    {checkPresentation.findingSummary} ·{" "}
                    {check.required ? copy("submission:auto.submissionDetailWorkspace.reviewNecessaryItems") : copy("submission:auto.submissionDetailWorkspace.optionalEnhancements")}
                  </p>
                </button>
              );
            })}
            {visible.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
                {copy("submission:auto.submissionDetailWorkspace.thereAreNoQualifyingChecks")}
              </div>
            )}
          </div>
          {selected && presentation && (
            <section className="min-w-0 overflow-hidden rounded-xl border border-slate-800 bg-[#151524] p-5">
              <div className="flex flex-wrap gap-2">
                <Badge variant="outline" className={checkTone(selected)}>
                  {presentation.conclusionLabel}
                </Badge>
                <Badge
                  variant="outline"
                  className="border-slate-700 text-slate-400"
                >
                  {presentation.executionLabel}
                </Badge>
                <Badge
                  variant="outline"
                  className={
                    selected.required
                      ? "border-amber-400/30 text-amber-200"
                      : "border-slate-700 text-slate-400"
                  }
                >
                  {selected.required ? copy("submission:auto.submissionDetailWorkspace.reviewNecessaryItems") : copy("submission:auto.submissionDetailWorkspace.optionalEnhancements")}
                </Badge>
              </div>
              <h3 className="mt-4 text-xl font-semibold text-white">
                {presentation.reviewTitle}
              </h3>
              <p className="mt-2 text-sm leading-6 text-slate-400">
                {presentation.guidance}
              </p>
              {run?.findings.length ? (
                <div className="mt-5 space-y-2">
                  {run.findings.map((finding) => (
                    <div
                      key={finding.id}
                      className="rounded-lg border border-slate-800 bg-slate-950/50 p-3"
                    >
                      <div className="break-all font-mono text-xs text-rose-300">
                        {finding.target_path ?? "-"}
                        {finding.start_line
                          ? `:${finding.start_line}`
                          : ""} · {finding.tool}/{finding.rule_id ?? "-"}
                      </div>
                      <p className="mt-2 text-sm text-slate-300">
                        {finding.message}
                      </p>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="mt-5 rounded-lg border border-slate-800 bg-slate-950/40 p-4 text-sm text-slate-500">
                  {copy("submission:auto.submissionDetailWorkspace.theCurrentResultsDoNotHaveAStructured")}
                </div>
              )}
              <VerificationDiagnosticGuide
                presentation={presentation}
                className="mt-5"
              />
              <div className="mt-5 flex flex-wrap gap-2">
                {presentation.showAuthorRepairTools && (
                  <Button
                    onClick={() =>
                      void copyText(
                        codingAgentContext(workspace, selected),
                        copy("submission:auto.submissionDetailWorkspace.copiedCodingAgentRepairContext"),
                      )
                    }
                  >
                    <Copy className="mr-2 h-4 w-4" />
                    {copy("submission:auto.submissionDetailWorkspace.copyToCodingAgent")}
                  </Button>
                )}
                {canAuthorRefresh && (
                  <Button
                    variant="outline"
                    disabled={requestingCheck !== null}
                    onClick={() => void onRequestCheck(selected)}
                  >
                    <RefreshCw
                      className={`mr-2 h-4 w-4 ${requestingCheck === selected.check_id ? "animate-spin" : ""}`}
                    />
                    {presentation.refreshLabel}
                  </Button>
                )}
                {selected.details_url && (
                  <Button asChild variant="outline">
                    <a
                      href={selected.details_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <ExternalLink className="mr-2 h-4 w-4" />
                      {copy("submission:auto.submissionDetailWorkspace.openActions")}
                    </a>
                  </Button>
                )}
              </div>
              <details className="mt-6 border-t border-slate-800 pt-4">
                <summary className="cursor-pointer text-xs text-slate-500">
                  {copy("submission:auto.submissionDetailWorkspace.technicalEvidenceAndOriginalResults")}
                </summary>
                <div className="mt-3 grid gap-3 sm:grid-cols-3">
                  <WorkspaceFact
                    label="Check ID"
                    value={selected.check_id}
                    mono
                  />
                  <WorkspaceFact
                    label={copy("submission:auto.submissionDetailWorkspace.lastRead")}
                    value={formatDateTime(selected.last_checked_at)}
                  />
                  <WorkspaceFact
                    label={copy("submission:auto.submissionDetailWorkspace.numberOfRuns")}
                    value={`${selected.attempt_count ?? 0}/${selected.max_attempts ?? 1}`}
                  />
                </div>
                {presentation.technicalMessage && (
                  <div className="mt-3 break-all font-mono text-xs text-slate-500">
                    {presentation.technicalMessage}
                  </div>
                )}
              </details>
            </section>
          )}
        </div>
      )}
      {workspace.automated_review.finding_diff && (
        <details className="rounded-xl border border-slate-800 p-4">
          <summary className="cursor-pointer text-sm text-slate-400">
            {copy("submission:auto.submissionDetailWorkspace.viewInspectionChangesFromThePreviousRevision")}
          </summary>
          <div className="mt-4">
            <ReviewFindingDiffPanel
              diff={workspace.automated_review.finding_diff}
              isError={false}
            />
          </div>
        </details>
      )}
    </div>
  );
}

/**
 * 意见正文：折叠态最多 6 行，超出才给展开按钮——正文很长时线程会被推出屏幕，
 * 而线程是这一屏的主要动作。折叠只是视觉裁切，展开后完整正文一字不少。
 *
 * 是否溢出靠挂载时量一次 DOM（`scrollHeight` 比 `clientHeight` 高就说明被
 * 裁掉了），不在 effect 里同步状态；换意见由外层的 key 触发重挂载重新测量。
 */
function FeedbackFindingBody({ body }: { body: string }) {
  const [expanded, setExpanded] = useState(false);
  const [clamped, setClamped] = useState(false);
  const measureClamp = useCallback((node: HTMLParagraphElement | null) => {
    if (!node) return;
    const update = () => setClamped(node.scrollHeight - node.clientHeight > 1);
    update();
    // 弹窗宽度会随视窗变化，换行数跟着变：观察这一段自身的尺寸，重新判断是否
    // 还被裁掉，别让展开按钮在窗口变窄后消失、把正文剩下的部分锁死。
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return (
    <div className="mt-5">
      <p
        ref={measureClamp}
        className={`whitespace-pre-wrap break-words text-sm leading-7 text-slate-300 [overflow-wrap:anywhere] ${expanded ? "" : "line-clamp-6"}`}
      >
        {body}
      </p>
      {/* 展开态下 `clamped` 会被量成 false，按钮要留着，否则收不回去。 */}
      {(clamped || expanded) && (
        <button
          type="button"
          onClick={() => setExpanded((current) => !current)}
          aria-expanded={expanded}
          className="mt-2 inline-flex items-center gap-1 rounded-md text-xs text-violet-300 hover:text-violet-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400/60"
        >
          {expanded ? (
            <ChevronUp className="h-3.5 w-3.5" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5" />
          )}
          {expanded
            ? copy("submission:auto.submissionDetailWorkspace.collapseComment")
            : copy("submission:auto.submissionDetailWorkspace.expandFullComment")}
        </button>
      )}
    </div>
  );
}

function WorkspaceFeedback({
  workspace,
  initialFindingId,
  onSubmitRevision,
  onThreadMessageSent,
}: {
  workspace: SubmissionWorkspace;
  initialFindingId?: number | null;
  onSubmitRevision: () => void;
  /** 意见线程发言成功后的静默重载，用于让列表上的留言数跟上。 */
  onThreadMessageSent: () => void | Promise<void>;
}) {
  const localizedSeverityMeta = severityMeta();
  const localizedTargetAreaLabels = targetAreaLabels();
  const localizedFeedbackDispositionMeta = feedbackDispositionMeta();
  /**
   * 深链指向的意见，只用于下面三个 state 的初值：命中就作为初始选中项
   * （R11.7），落空就保持无选中并提示不可访问（R11.10）。挂载后一切由用户
   * 交互接管。
   */
  const deepLinkedFinding =
    initialFindingId != null
      ? (workspace.feedback.find((item) => item.id === initialFindingId) ?? null)
      : null;
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SubmissionFeedbackMode>(
    // 深链的那条意见可能已解决或属于历史 Revision，默认的「待处理」过滤会把它
    // 藏起来，此时初始过滤放宽到全部，否则谈不上「初始选中」。
    deepLinkedFinding && deepLinkedFinding.disposition !== "current_action"
      ? "all"
      : "current",
  );
  const [selectedId, setSelectedId] = useState(
    deepLinkedFinding?.id ??
      workspace.feedback.find((item) => !item.is_resolved)?.id ??
      workspace.feedback[0]?.id ??
      0,
  );
  // 深链落空时记住那个 id：既用来渲染不可访问提示，也用来压住默认选中，直到
  // 用户自己在列表里选一条。
  const [unavailableFindingId, setUnavailableFindingId] = useState<
    number | null
  >(initialFindingId != null && !deepLinkedFinding ? initialFindingId : null);
  const searchableFeedback = workspace.feedback.map((item) => {
    return {
      ...item,
      is_current_action: item.actionable,
      search_text: [
        // 搜索索引不是展示文案：既放当前语言的「第 N 稿」，也保留 `Revision N`，
        // 这样改用词之后搜「第 3 稿」能命中，习惯搜 `Revision 3` 的也不会落空。
        copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: item.revision_number }),
        `Revision ${item.revision_number}`,
        localizedSeverityMeta[item.severity].label,
        localizedTargetAreaLabels[item.target_area],
        localizedFeedbackDispositionMeta[item.disposition].label,
      ].join(" "),
    };
  });
  const visible = filterSubmissionFeedback(searchableFeedback, { mode, query });
  const feedbackCounts = {
    current: workspace.feedback.filter(
      (item) => item.disposition === "current_action",
    ).length,
    awaiting_recheck: workspace.feedback.filter(
      (item) => item.disposition === "awaiting_recheck",
    ).length,
    resolved: workspace.feedback.filter(
      (item) => item.disposition === "resolved",
    ).length,
    historical: workspace.feedback.filter(
      (item) => item.disposition === "historical",
    ).length,
  };
  const selected =
    unavailableFindingId !== null
      ? undefined
      : (visible.find((item) => item.id === selectedId) ?? visible[0]);
  const selectedIsCurrentReviewTarget = Boolean(
    selected &&
    selected.snapshot_id === workspace.submission.current_snapshot_id &&
    selected.case_id === workspace.submission.current_review_case_id,
  );
  const selectedIsCurrentAction = Boolean(selected?.actionable);
  return (
    <div className="space-y-5">
      <section>
        <h2 className="text-2xl font-semibold text-white">{copy("submission:auto.submissionDetailWorkspace.reviewComments")}</h2>
        <p className="mt-2 text-sm text-slate-500">
          {copy("submission:auto.submissionDetailWorkspace.commentsAreLinkedToTheRevisionInWhich")}
        </p>
      </section>
      <div className="flex flex-wrap gap-2 rounded-xl border border-slate-800 bg-[#151524] p-3">
        <label className="flex min-w-56 flex-1 items-center gap-2 rounded-lg border border-slate-700 bg-slate-950/50 px-3 focus-within:border-violet-400/60 focus-within:ring-2 focus-within:ring-violet-400/20">
          <Search className="h-4 w-4 text-slate-600" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={copy("submission:auto.submissionDetailWorkspace.searchForCommentsDocumentsOrContent")}
            className="h-9 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-600"
          />
        </label>
        <div className="flex max-w-full overflow-x-auto rounded-lg bg-slate-950/50 p-1">
          {(
            [
              ["current", copy("submission:auto.submissionDetailWorkspace.pendingValue", { value1: feedbackCounts.current })],
              ["awaiting_recheck", copy("submission:auto.submissionDetailWorkspace.pendingReviewValue", { value1: feedbackCounts.awaiting_recheck })],
              ["resolved", copy("submission:auto.submissionDetailWorkspace.resolvedValue", { value1: feedbackCounts.resolved })],
              ["historical", copy("submission:auto.submissionDetailWorkspace.historyValue", { value1: feedbackCounts.historical })],
              ["all", copy("submission:auto.submissionDetailWorkspace.allValue", { value1: workspace.feedback.length })],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setMode(key)}
              className={`min-h-9 whitespace-nowrap rounded-md px-3 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400/60 ${mode === key ? "bg-violet-400/15 text-violet-200" : "text-slate-500 hover:text-slate-300"}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {unavailableFindingId !== null && (
        <div
          role="status"
          className="flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-sm leading-6 text-amber-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            {copy("submission:auto.submissionDetailWorkspace.theReviewCommentPointedToByTheNotificationCannotBeAccessed", { value1: unavailableFindingId })}
          </span>
        </div>
      )}
      {workspace.feedback.length === 0 ? (
        <section className="rounded-2xl border border-dashed border-slate-800 p-9 text-center">
          <MessageSquareText className="mx-auto h-8 w-8 text-slate-600" />
          <h3 className="mt-4 font-medium text-white">{copy("submission:auto.submissionDetailWorkspace.theAuditorHasNotCommentedYet")}</h3>
        </section>
      ) : (
        <div className="grid min-h-[430px] gap-4 lg:grid-cols-[350px_minmax(0,1fr)]">
          <div className="space-y-2">
            {visible.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setSelectedId(item.id);
                  setUnavailableFindingId(null);
                }}
                className={`w-full rounded-xl border p-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400/60 ${selected?.id === item.id ? "border-violet-400/40 bg-violet-400/[0.06]" : "border-slate-800 bg-[#151524] hover:border-slate-700"}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-500">
                    {copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: item.revision_number })} ·{" "}
                    {localizedTargetAreaLabels[item.target_area]}
                  </span>
                  <Badge
                    variant="outline"
                    className={
                      localizedFeedbackDispositionMeta[item.disposition].className
                    }
                  >
                    {localizedFeedbackDispositionMeta[item.disposition].label}
                  </Badge>
                </div>
                <p className="mt-3 line-clamp-3 break-words text-sm leading-6 text-slate-200 [overflow-wrap:anywhere]">
                  {item.body}
                </p>
                <div className="mt-2 flex items-start justify-between gap-2">
                  <span className="min-w-0 flex-1 break-all font-mono text-[11px] text-slate-600">
                    {item.target_ref ?? copy("submission:auto.submissionDetailWorkspace.noFileSpecified")}
                  </span>
                  {(item.thread?.message_count ?? 0) > 0 && (
                    <span className="flex shrink-0 items-center gap-1 text-[11px] text-slate-500">
                      <MessageSquareText className="h-3 w-3" aria-hidden="true" />
                      {copy("submission:auto.submissionDetailWorkspace.valueMessagesInThread", { value1: item.thread?.message_count ?? 0 })}
                    </span>
                  )}
                </div>
              </button>
            ))}
            {visible.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
                {copy("submission:auto.submissionDetailWorkspace.noCommentsMatchingTheCriteria")}
              </div>
            )}
          </div>
          {selected && (
            <section className="min-w-0 rounded-xl border border-slate-800 bg-[#151524] p-5">
              <div className="flex flex-wrap items-center gap-2">
                <UserRound className="h-4 w-4 text-violet-300" />
                <span className="text-xs text-slate-500">
                  {copy("submission:auto.submissionDetailWorkspace.marketAuditorValueRevisionValue", {
                    value1: formatDateTime(selected.created_at),
                    value2: selected.revision_number,
                  })}
                </span>
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Badge
                  variant="outline"
                  className={
                    localizedFeedbackDispositionMeta[selected.disposition].className
                  }
                >
                  {localizedFeedbackDispositionMeta[selected.disposition].label}
                </Badge>
                <Badge
                  variant="outline"
                  className={localizedSeverityMeta[selected.severity].className}
                >
                  {localizedSeverityMeta[selected.severity].label}
                </Badge>
                <Badge variant="outline">
                  {localizedTargetAreaLabels[selected.target_area]}
                </Badge>
                {selected.target_ref && (
                  <Badge
                    variant="outline"
                    className="max-w-full whitespace-normal break-all text-left font-mono"
                  >
                    {selected.target_ref}
                  </Badge>
                )}
              </div>
              {/*
                key 让每条意见换成一份新的折叠状态：切意见时正文回到折叠态，
                也重新量一次是否真的溢出，不需要在 effect 里同步。
              */}
              <FeedbackFindingBody key={selected.id} body={selected.body} />
              {selectedIsCurrentAction &&
                workspace.submission.status !== "closed" && (
                  <div className="mt-6">
                    <Button
                      onClick={onSubmitRevision}
                      className="bg-violet-500 text-white hover:bg-violet-400"
                    >
                      <GitCommitHorizontal className="mr-2 h-4 w-4" />
                      {copy("submission:auto.submissionDetailWorkspace.submitFixNotesAndNewRevision")}
                    </Button>
                    <p className="mt-2 text-xs text-slate-600">
                      {copy("submission:auto.submissionDetailWorkspace.youCanAlsoAskInTheThreadBelow")}
                    </p>
                  </div>
                )}
              {!selected.is_resolved && !selectedIsCurrentAction && (
                <div className="mt-6 rounded-lg border border-slate-800 bg-slate-950/40 p-3 text-xs leading-5 text-slate-500">
                  {selected.disposition === "awaiting_recheck"
                    ? copy("submission:auto.submissionDetailWorkspace.youHaveSubmittedAFixThroughRevisionValue", { value1: selected.superseded_by_revision ?? workspace.overview.current_revision })
                    : !selectedIsCurrentReviewTarget
                      ? copy("submission:auto.submissionDetailWorkspace.thisIsAnUnresolvedRecordOfHistoricalRevision")
                      : workspace.submission.status === "closed"
                        ? copy("submission:auto.submissionDetailWorkspace.thisIsAnOpinionRetainedInTheReview")
                        : copy("submission:auto.submissionDetailWorkspace.thisIsARecordForTheCurrentReview")}
                </div>
              )}
              {/*
                线程内联在详情面板里，读着这条意见就地问一句；不用弹窗或抽屉，
                否则正文与追问会被拆到两个层里。面板自己按意见 id 重挂载。
              */}
              <div className="mt-6 border-t border-slate-800 pt-5">
                <h3 className="text-sm font-medium text-white">
                  {copy("submission:auto.submissionDetailWorkspace.askAboutThisComment")}
                </h3>
                <div className="mt-3">
                  <ReviewFindingThreadPanel
                    submissionId={workspace.submission.id}
                    findingId={selected.id}
                    audience="author"
                    onMessageSent={onThreadMessageSent}
                  />
                </div>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}

function WorkspaceRevisions({
  workspace,
  onUpdated,
}: {
  workspace: SubmissionWorkspace;
  onUpdated: () => Promise<void>;
}) {
  const snapshot = workspace.submission.current_snapshot;
  const [formOpen, setFormOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [form, setForm] = useState({
    note: "",
    submitted_ref: snapshot?.submitted_ref ?? "",
    resolved_commit: snapshot?.resolved_commit ?? "",
    description: snapshot?.description ?? "",
    license_name: snapshot?.license_name ?? "",
  });
  const normalizedRef = form.submitted_ref.trim();
  const normalizedCommit = form.resolved_commit.trim();
  const refChanged = normalizedRef !== (snapshot?.submitted_ref ?? "");
  const commitChanged =
    normalizedCommit.toLocaleLowerCase() !==
    (snapshot?.resolved_commit ?? "").toLocaleLowerCase();
  const codeTargetChanged = refChanged || commitChanged;
  const descriptionChanged =
    form.description.trim() !== (snapshot?.description ?? "");
  const licenseChanged =
    form.license_name.trim() !== (snapshot?.license_name ?? "");
  const metadataChanged = descriptionChanged || licenseChanged;
  const revisionValidation = validateSubmissionRevisionDraft({
    note: form.note,
    resolvedCommit: form.resolved_commit,
    currentCommit: snapshot?.resolved_commit,
    submittedRef: form.submitted_ref,
    currentRef: snapshot?.submitted_ref,
    metadataChanged,
  });
  async function submitRevision() {
    if (!revisionValidation.canSubmit) {
      setError(revisionValidation.issues[0] ?? copy("submission:auto.submissionDetailWorkspace.pleaseCheckRevisionInformation"));
      return;
    }
    setSubmitting(true);
    setError("");
    let refreshAfterConflict = false;
    try {
      await submissionsApi.createRevision(workspace.submission.id, {
        base_snapshot_id: snapshot!.id,
        note: form.note.trim(),
        ...(codeTargetChanged
          ? {
              submitted_ref: normalizedRef || null,
              resolved_commit: normalizedCommit,
            }
          : {}),
        ...(descriptionChanged
          ? { description: form.description.trim() || null }
          : {}),
        ...(licenseChanged
          ? { license_name: form.license_name.trim() || null }
          : {}),
      });
      await onUpdated();
      setFormOpen(false);
      setForm((value) => ({ ...value, note: "" }));
      notifySuccess(copy("submission:auto.submissionDetailWorkspace.newRevisionSubmitted"));
    } catch (submitError) {
      const normalized = normalizeError(submitError);
      refreshAfterConflict = normalized.status === 409;
      const resultUnknown = normalized.status === 0;
      const userMessage = resultUnknown
        ? copy("submission:auto.submissionDetailWorkspace.revisionSubmissionResultUnknown")
        : getErrorMessage(submitError, copy("submission:auto.submissionDetailWorkspace.failedToSubmitUpdate"));
      setError(userMessage);
      reportError(submitError, {
        title: refreshAfterConflict ? copy("submission:auto.submissionDetailWorkspace.applicationStatusHasChanged") : copy("submission:auto.submissionDetailWorkspace.failedToSubmitApplicationForUpdate"),
        userMessage: refreshAfterConflict
          ? copy("submission:auto.submissionDetailWorkspace.itHasBeenRefreshedToTheLatestRevision")
          : resultUnknown
            ? userMessage
            : undefined,
        context: {
          module: "submissionDetailWorkspace",
          action: "createRevision",
          submissionId: workspace.submission.id,
        },
      });
    } finally {
      setSubmitting(false);
    }
    if (refreshAfterConflict) {
      await onUpdated();
    }
  }
  return (
    <div className="space-y-5">
      <section className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-xs font-medium uppercase tracking-[0.18em] text-blue-300">
            {copy("submission:auto.submissionDetailWorkspace.theRepairProcessRemainsInTheSameApplication")}
          </div>
          <h2 className="mt-2 text-2xl font-semibold text-white">{copy("submission:auto.submissionDetailWorkspace.versionUpdate")}</h2>
          <p className="mt-2 text-sm text-slate-500">
            {copy("submission:auto.submissionDetailWorkspace.eachRevisionLocksOneCommitAndReviewComments")}
          </p>
        </div>
        {workspace.submission.status !== "closed" && (
          <Button onClick={() => setFormOpen((value) => !value)}>
            {formOpen ? copy("submission:auto.submissionDetailWorkspace.closeSubmissionForm") : copy("submission:auto.submissionDetailWorkspace.submitNewRevision")}
          </Button>
        )}
      </section>
      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-200">
          {error}
        </div>
      )}
      {formOpen && (
        <section className="rounded-xl border border-blue-400/25 bg-blue-400/[0.04] p-5">
          {codeTargetChanged ? (
            <ol className="mb-5 grid gap-2 text-xs text-slate-400 sm:grid-cols-3">
              <li className="rounded-lg border border-slate-800 bg-slate-950/30 p-3">
                <span className="mr-2 text-blue-300">1</span>
                {copy("submission:auto.submissionDetailWorkspace.repairLocallyAndRunProjectCheck")}
              </li>
              <li className="rounded-lg border border-slate-800 bg-slate-950/30 p-3">
                <span className="mr-2 text-blue-300">2</span>
                {copy("submission:auto.submissionDetailWorkspace.commitAndPushToTheRemoteRepository")}
              </li>
              <li className="rounded-lg border border-slate-800 bg-slate-950/30 p-3">
                <span className="mr-2 text-blue-300">3</span>
                {copy("submission:auto.submissionDetailWorkspace.fillInTheNewCompleteShaAndSubmit")}
              </li>
            </ol>
          ) : (
            <div className="mb-5 rounded-lg border border-slate-800 bg-slate-950/30 p-3 text-xs leading-5 text-slate-400">
              {copy("submission:auto.submissionDetailWorkspace.youCanOnlyUpdateTheIntroductionOrOpen")}
            </div>
          )}
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2 md:col-span-2">
              <Label htmlFor="workspace-revision-note">{copy("submission:auto.submissionDetailWorkspace.repairInstructions")}</Label>
              <Textarea
                id="workspace-revision-note"
                value={form.note}
                onChange={(event) =>
                  setForm((value) => ({ ...value, note: event.target.value }))
                }
                placeholder={copy("submission:auto.submissionDetailWorkspace.explainWhichInspectionIssuesAndAuditCommentsWere")}
                className="min-h-20 border-slate-700 bg-slate-950/50"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="workspace-revision-ref">{copy("submission:auto.submissionDetailWorkspace.branchOrTag")}</Label>
              <Input
                id="workspace-revision-ref"
                value={form.submitted_ref}
                onChange={(event) =>
                  setForm((value) => ({
                    ...value,
                    submitted_ref: event.target.value,
                  }))
                }
                className="border-slate-700 bg-slate-950/50"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="workspace-revision-commit">
                {copy("submission:auto.submissionDetailWorkspace.commitFillInTheNewShaWhenThe")}
              </Label>
              <Input
                id="workspace-revision-commit"
                value={form.resolved_commit}
                onChange={(event) =>
                  setForm((value) => ({
                    ...value,
                    resolved_commit: event.target.value,
                  }))
                }
                className="border-slate-700 bg-slate-950/50 font-mono"
              />
            </div>
          </div>
          <details className="mt-4 rounded-lg border border-slate-800 bg-slate-950/30 p-4">
            <summary className="cursor-pointer text-sm text-slate-400">
              {copy("submission:auto.submissionDetailWorkspace.alsoUpdateTheIntroductionOrOpenSourceAgreement")}
            </summary>
            <div className="mt-4 grid gap-4 md:grid-cols-[minmax(0,1fr)_220px]">
              <div className="space-y-2">
                <Label htmlFor="workspace-revision-description">{copy("submission:auto.submissionDetailWorkspace.plugInIntroduction")}</Label>
                <Textarea
                  id="workspace-revision-description"
                  value={form.description}
                  onChange={(event) =>
                    setForm((value) => ({
                      ...value,
                      description: event.target.value,
                    }))
                  }
                  className="min-h-20 border-slate-700 bg-slate-950/50"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="workspace-revision-license">{copy("submission:auto.submissionDetailWorkspace.openSourceAgreement")}</Label>
                <Input
                  id="workspace-revision-license"
                  value={form.license_name}
                  onChange={(event) =>
                    setForm((value) => ({
                      ...value,
                      license_name: event.target.value,
                    }))
                  }
                  placeholder={copy("submission:auto.submissionDetailWorkspace.forExampleMit")}
                  className="border-slate-700 bg-slate-950/50"
                />
              </div>
            </div>
          </details>
          {revisionValidation.issues.length > 0 && (
            <ul className="mt-4 space-y-1 text-xs text-amber-200/80">
              {revisionValidation.issues.map((issue) => (
                <li key={issue}>• {issue}</li>
              ))}
            </ul>
          )}
          <div className="mt-4 flex justify-end">
            <Button
              disabled={submitting || !revisionValidation.canSubmit}
              onClick={() => void submitRevision()}
            >
              {submitting ? copy("submission:auto.submissionDetailWorkspace.submitting") : copy("submission:auto.submissionDetailWorkspace.confirmSubmissionOfNewRevision")}
            </Button>
          </div>
        </section>
      )}
      <div className="space-y-3">
        {workspace.revisions.map((revision, index) => (
          <article
            key={revision.snapshot.id}
            className={`rounded-xl border p-4 ${index === 0 ? "border-blue-400/30 bg-blue-400/[0.04]" : "border-slate-800 bg-[#151524]"}`}
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-400/10 text-blue-300">
                  <GitBranch className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <h3 className="font-medium text-white">
                    {index === 0
                      ? copy("submission:auto.submissionDetailWorkspace.revisionValueCurrentReviewVersion", { value1: revision.snapshot.revision_number })
                      : copy("submission:auto.submissionDetailWorkspace.revisionValue", { value1: revision.snapshot.revision_number })}
                  </h3>
                  <div className="mt-1 flex min-w-0 items-center gap-1">
                    <p className="min-w-0 break-all font-mono text-xs text-slate-500">
                      {revision.snapshot.resolved_commit ?? copy("submission:auto.submissionDetailWorkspace.unlockedCommit")}
                    </p>
                    {revision.snapshot.resolved_commit && (
                      <button
                        type="button"
                        onClick={() =>
                          void copyText(
                            revision.snapshot.resolved_commit ?? "",
                            copy("submission:auto.submissionDetailWorkspace.copiedRevisionValueCommit", { value1: revision.snapshot.revision_number }),
                          )
                        }
                        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-slate-500 hover:bg-slate-800 hover:text-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60"
                        aria-label={copy("submission:auto.submissionDetailWorkspace.copyRevisionValueCommit", { value1: revision.snapshot.revision_number })}
                        title={copy("submission:auto.submissionDetailWorkspace.copyCommit")}
                      >
                        <Copy className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {revision.snapshot.commit_url && (
                      <Button
                        asChild
                        size="icon"
                        variant="ghost"
                        className="h-9 w-9 text-slate-500 hover:text-blue-300"
                      >
                        <a
                          href={revision.snapshot.commit_url}
                          target="_blank"
                          rel="noreferrer"
                          aria-label={copy("submission:auto.submissionDetailWorkspace.openRevisionValueCommit", { value1: revision.snapshot.revision_number })}
                          title={copy("submission:auto.submissionDetailWorkspace.openCommit")}
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                      </Button>
                    )}
                  </div>
                </div>
              </div>
              <div className="flex gap-2">
                {revision.review_status && (
                  <Badge variant="outline">
                    {revision.review_status === "open" ? copy("submission:auto.submissionDetailWorkspace.underReview") : copy("submission:auto.submissionDetailWorkspace.ended")}
                  </Badge>
                )}
                {revision.unresolved_feedback_count > 0 && (
                  <Badge
                    variant="outline"
                    className="border-amber-400/30 text-amber-200"
                  >
                    {revision.unresolved_feedback_count} {copy("submission:auto.submissionDetailWorkspace.itemUnresolved")}
                  </Badge>
                )}
              </div>
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-3">
              <WorkspaceFact
                label={copy("submission:auto.submissionDetailWorkspace.submitRef")}
                value={revision.snapshot.submitted_ref}
                mono
              />
              <WorkspaceFact
                label={copy("submission:auto.submissionDetailWorkspace.submissionTime")}
                value={formatDateTime(revision.snapshot.created_at)}
              />
              <WorkspaceFact
                label={copy("submission:auto.submissionDetailWorkspace.auditConclusion")}
                value={decisionLabel(revision.decision)}
              />
            </div>
            {revision.decision_summary && (
              <p className="mt-4 rounded-lg bg-slate-950/40 p-3 text-sm text-slate-400">
                {revision.decision_summary}
              </p>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}

function WorkspaceActivity({
  workspace,
  loadingOlder,
  onLoadOlder,
}: {
  workspace: SubmissionWorkspace;
  loadingOlder: boolean;
  onLoadOlder: () => void;
}) {
  const [preset, setPreset] = useState<SubmissionActivityPreset>("important");
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<string[]>([]);
  const groups = filterSubmissionActivityGroups(workspace.activity.groups, {
    preset,
    query,
  });
  const foldedCount = workspace.activity.groups
    .filter((group) => group.importance === "technical")
    .reduce((sum, group) => sum + group.raw_count, 0);
  return (
    <div className="space-y-5">
      <section>
        <h2 className="text-2xl font-semibold text-white">{copy("submission:auto.submissionDetailWorkspace.activityRecord")}</h2>
        <p className="mt-2 text-sm text-slate-500">
          {copy("submission:auto.submissionDetailWorkspace.theOriginalEventsAreKeptIntactByThe")}
          {workspace.activity.has_more &&
            copy("submission:auto.submissionDetailWorkspace.currentlyShowingTheLatestValueItems", { value1: workspace.activity.raw_count })}
        </p>
      </section>
      <div className="space-y-3 rounded-xl border border-slate-800 bg-[#151524] p-3">
        <label className="flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-950/50 px-3 focus-within:border-blue-400/60 focus-within:ring-2 focus-within:ring-blue-400/20">
          <Search className="h-4 w-4 text-slate-600" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={copy("submission:auto.submissionDetailWorkspace.searchForDescriptionCommitRevisionOrOperator")}
            className="h-10 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-600"
          />
        </label>
        <div className="flex flex-wrap gap-1">
          {(
            [
              ["important", copy("submission:auto.submissionDetailWorkspace.importantChanges")],
              ["mine", copy("submission:auto.submissionDetailWorkspace.relatedToMe")],
              ["system", copy("submission:auto.submissionDetailWorkspace.systemTroubleshooting")],
              ["all", workspace.activity.has_more ? copy("submission:auto.submissionDetailWorkspace.allOnThisPage") : copy("submission:auto.submissionDetailWorkspace.allRecords")],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setPreset(key)}
              className={`rounded-lg px-3 py-2 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${preset === key ? "bg-blue-400/15 text-blue-200" : "text-slate-500 hover:bg-slate-800"}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="rounded-xl border border-slate-800 bg-[#131320]">
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 text-xs text-slate-500">
          <span>{copy("submission:auto.submissionDetailWorkspace.showingValueGroupedRecords", { value1: groups.length })}</span>
          <span>
            {copy("submission:auto.submissionDetailWorkspace.underlyingRawEventsValueValue", {
              value1: workspace.activity.raw_count,
              value2: workspace.activity.total_raw_count,
            })}
          </span>
        </div>
        {workspace.activity.has_more && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-amber-500/20 bg-amber-500/[0.04] px-4 py-3 text-xs leading-5 text-amber-200/80">
            <span>
              {copy("submission:auto.submissionDetailWorkspace.olderRecordsNotLoadedSearchCoversValueRecords", { value1: workspace.activity.raw_count })}
            </span>
            <button
              type="button"
              disabled={loadingOlder}
              onClick={onLoadOlder}
              className="shrink-0 rounded-lg border border-amber-400/20 px-3 py-1.5 font-medium text-amber-100 transition hover:bg-amber-400/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60 disabled:cursor-wait disabled:opacity-60"
            >
              {loadingOlder ? copy("submission:auto.submissionDetailWorkspace.loading2") : copy("submission:auto.submissionDetailWorkspace.loadOlderRecords")}
            </button>
          </div>
        )}
        {preset === "important" && foldedCount > 0 && (
          <button
            type="button"
            onClick={() => setPreset("system")}
            className="flex w-full items-center justify-between border-b border-slate-800 bg-blue-400/[0.025] px-4 py-3 text-left text-xs text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400/60"
          >
            <span className="text-blue-300">
              {copy("submission:auto.submissionDetailWorkspace.valueTechnicalActivitiesWeakenedNoSeparateDevelopmentTasks", { value1: foldedCount })}
            </span>
            <span className="flex items-center gap-1 text-blue-300">
              {copy("submission:auto.submissionDetailWorkspace.check")}
              <ChevronRight className="h-3.5 w-3.5" />
            </span>
          </button>
        )}
        {groups.map((group) => {
          const item = group.items[0];
          const presentation = presentReviewTimelineItem(item);
          const isExpanded = expanded.includes(group.id);
          return (
            <article
              key={group.id}
              className="border-b border-slate-800 p-4 last:border-0"
            >
              <div className="flex gap-3">
                <span
                  className={`mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${group.actor_role === "reviewer" ? "bg-violet-400/10 text-violet-300" : group.actor_role === "author" ? "bg-blue-400/10 text-blue-300" : "bg-slate-800 text-slate-400"}`}
                >
                  {group.actor_role === "reviewer" ? (
                    <UserRound className="h-4 w-4" />
                  ) : group.actor_role === "author" ? (
                    <GitCommitHorizontal className="h-4 w-4" />
                  ) : (
                    <Bot className="h-4 w-4" />
                  )}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-medium text-slate-100">
                        {presentation.title}
                        {group.raw_count > 1 ? copy("submission:auto.submissionDetailWorkspace.valueTimes", { value1: group.raw_count }) : ""}
                      </h3>
                      <p className="mt-1 text-xs leading-5 text-slate-500">
                        {presentation.description ??
                          presentation.nextActorLabel ??
                          copy("submission:auto.submissionDetailWorkspace.statusHasBeenRecorded")}
                      </p>
                    </div>
                    <time className="font-mono text-[11px] text-slate-600">
                      {formatReviewTimelineOccurredAt(group.ended_at)}
                    </time>
                  </div>
                  {group.raw_count > 1 && (
                    <button
                      type="button"
                      onClick={() =>
                        setExpanded((current) =>
                          current.includes(group.id)
                            ? current.filter((id) => id !== group.id)
                            : [...current, group.id],
                        )
                      }
                      className="mt-3 flex items-center gap-1 rounded text-xs text-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60"
                    >
                      {isExpanded ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                      {isExpanded
                        ? copy("submission:auto.submissionDetailWorkspace.collapseOriginalEvent")
                        : copy("submission:auto.submissionDetailWorkspace.expandValueRawEvents", { value1: group.raw_count })}
                    </button>
                  )}
                  {isExpanded && (
                    <div className="mt-3 space-y-2 rounded-lg border border-slate-800 bg-slate-950/40 p-3 text-[11px] text-slate-500">
                      {group.items.map((raw) => {
                        const rawPresentation = presentReviewTimelineItem(raw);
                        return (
                          <div
                            key={raw.id}
                            className="rounded-md border border-slate-800/80 p-2"
                          >
                            <div className="flex flex-wrap justify-between gap-2">
                              <span className="font-medium text-slate-300">
                                {rawPresentation.title}
                              </span>
                              <time className="font-mono text-slate-600">
                                {formatReviewTimelineOccurredAt(
                                  raw.occurred_at,
                                )}
                              </time>
                            </div>
                            <p className="mt-1 leading-5">
                              {raw.detail ??
                                rawPresentation.description ??
                                copy("submission:auto.submissionDetailWorkspace.statusHasBeenRecorded")}
                            </p>
                            <div className="mt-1 flex flex-wrap gap-x-3 font-mono text-slate-600">
                              <span>{raw.id}</span>
                              {raw.check_id && <span>{raw.check_id}</span>}
                              {raw.outcome && <span>{copy("submission:auto.submissionDetailWorkspace.result")} {raw.outcome}</span>}
                              {raw.finding_count != null && (
                                <span>{raw.finding_count} {copy("submission:auto.submissionDetailWorkspace.discoveries")}</span>
                              )}
                              {raw.next_actor && (
                                <span>{copy("submission:auto.submissionDetailWorkspace.nextParty")} {raw.next_actor}</span>
                              )}
                            </div>
                            {Object.keys(raw.metadata).length > 0 && (
                              <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-all rounded bg-black/20 p-2 font-mono text-slate-600">
                                {JSON.stringify(raw.metadata, null, 2)}
                              </pre>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>
            </article>
          );
        })}
        {groups.length === 0 && (
          <div className="p-10 text-center text-sm text-slate-500">
            {copy("submission:auto.submissionDetailWorkspace.thereAreNoRecordsMatchingTheCurrentFilter")}
          </div>
        )}
      </div>
    </div>
  );
}
