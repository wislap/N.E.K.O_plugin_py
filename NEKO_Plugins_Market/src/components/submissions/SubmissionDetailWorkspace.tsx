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
import { VerificationDiagnosticGuide } from "@/components/review/VerificationDiagnosticGuide";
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
  formatReviewTimelineOccurredAt,
  presentReviewTimelineItem,
} from "@/lib/review-timeline-presentation";
import {
  latestSubmissionFindings,
  presentSubmissionReviewProgress,
  presentVerificationCheck,
} from "@/lib/submission-review-presentation";
import {
  submissionsApi,
  type PluginSubmission,
  type SubmissionReviewCheck,
  type SubmissionWorkspace,
  type SubmissionWorkspaceFeedbackItem,
} from "@/services/submissions";

type WorkspaceSection =
  "overview" | "checks" | "feedback" | "revisions" | "activity";

interface SubmissionDetailWorkspaceProps {
  submissionId: number | null;
  fallbackSubmission?: PluginSubmission | null;
  onOpenChange: (open: boolean) => void;
  onSubmissionChanged: () => void;
}

const severityMeta: Record<
  SubmissionWorkspaceFeedbackItem["severity"],
  { label: string; className: string }
> = {
  critical: {
    label: "必须修复",
    className: "border-rose-500/30 bg-rose-500/10 text-rose-300",
  },
  major: {
    label: "重要问题",
    className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
  },
  minor: {
    label: "一般建议",
    className: "border-blue-500/30 bg-blue-500/10 text-blue-300",
  },
  nitpick: {
    label: "细节建议",
    className: "border-slate-500/30 bg-slate-500/10 text-slate-300",
  },
};

const targetAreaLabels: Record<
  SubmissionWorkspaceFeedbackItem["target_area"],
  string
> = {
  ownership: "所有权",
  metadata: "元数据",
  code: "代码",
  security: "安全",
  packaging: "打包",
  license: "协议",
  docs: "文档",
  release: "发布",
  other: "其他",
};

const feedbackDispositionMeta: Record<
  SubmissionWorkspaceFeedbackItem["disposition"],
  { label: string; className: string }
> = {
  current_action: {
    label: "当前待处理",
    className: "border-rose-500/30 bg-rose-500/10 text-rose-300",
  },
  awaiting_recheck: {
    label: "已提交，待复核",
    className: "border-amber-500/30 bg-amber-500/10 text-amber-200",
  },
  resolved: {
    label: "已解决",
    className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  },
  historical: {
    label: "历史记录",
    className: "border-slate-500/30 bg-slate-500/10 text-slate-300",
  },
};

function formatDateTime(value?: string | null) {
  if (!value) return "-";
  return new Date(value).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function statusLabel(submission?: PluginSubmission | null) {
  if (!submission) return "载入中";
  if (submission.status === "closed") {
    if (submission.decision === "approved") return "已通过";
    if (submission.decision === "rejected") return "未通过";
    return "已关闭";
  }
  if (submission.status === "in_review") return "审核流程中";
  if (submission.status === "draft") return "草稿";
  return "已提交";
}

function decisionLabel(value?: PluginSubmission["decision"] | null) {
  if (value === "approved") return "已通过";
  if (value === "rejected") return "未通过";
  if (value === "canceled") return "已撤回";
  if (value === "superseded") return "已被新申请替代";
  return "尚无结论";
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
      title: "复制修复上下文失败",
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
    plugin_id: workspace.submission.current_snapshot?.plugin_slug,
  });
  const run = workspace.automated_review.evidence?.runs
    .filter((item) => item.check_id === check.check_id)
    .sort(
      (left, right) =>
        right.completed_at.localeCompare(left.completed_at) ||
        right.id - left.id,
    )[0];
  return [
    `插件：${workspace.submission.current_snapshot?.plugin_name ?? "-"}`,
    `仓库：${workspace.submission.current_snapshot?.repo_url ?? "-"}`,
    `Commit：${workspace.submission.current_snapshot?.resolved_commit ?? "-"}`,
    `检查：${check.label}`,
    `诊断：${check.diagnostic_message ?? "请查看结构化问题"}`,
    ...presentation.actionSteps.map(
      (step, index) => `处理步骤 ${index + 1}：${step}`,
    ),
    ...(presentation.workflowTemplate
      ? ["标准 Verify Workflow 模板：", presentation.workflowTemplate]
      : []),
    ...(run?.findings ?? []).map(
      (finding) =>
        `${finding.target_path ?? "-"}${finding.start_line ? `:${finding.start_line}` : ""} ` +
        `${finding.tool}/${finding.rule_id ?? "-"} ${finding.message}`,
    ),
    "目标：修复后运行本地检查，push 新 commit，并在原申请中提交 Revision。",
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
            onClick={() => void copyText(value, `已复制${label}`)}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-slate-500 transition-colors hover:bg-slate-800 hover:text-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60"
            aria-label={`复制${label}`}
            title={`复制${label}`}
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
  onOpenChange,
  onSubmissionChanged,
}: SubmissionDetailWorkspaceProps) {
  const [workspace, setWorkspace] = useState<SubmissionWorkspace | null>(null);
  const [section, setSection] = useState<WorkspaceSection>("overview");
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
      setError(getErrorMessage(loadError, "申请工作台加载失败"));
      reportError(loadError, {
        title: "申请工作台加载失败",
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
      setSection("overview");
      void loadWorkspace(submissionId);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [loadWorkspace, submissionId]);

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
        title: "更早活动记录加载失败",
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
          title: "自动检查状态刷新失败",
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
    { key: "overview" as const, label: "概览", icon: CircleDot },
    {
      key: "checks" as const,
      label: "自动检查",
      icon: ListChecks,
      badge: automaticFailed || (checks.length ? "通过" : "-"),
    },
    {
      key: "feedback" as const,
      label: "审核意见",
      icon: MessageSquareText,
      badge: workspace?.overview.current_feedback_action_count ?? 0,
    },
    {
      key: "revisions" as const,
      label: "版本更新",
      icon: GitBranch,
      badge: workspace?.revisions.length ?? 0,
    },
    {
      key: "activity" as const,
      label: "活动记录",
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
      await submissionsApi.enqueueCheck(
        submissionId,
        snapshot.id,
        check.check_id,
      );
      await loadWorkspace(submissionId, true);
      notifySuccess("已请求重新读取验证状态");
    } catch (requestError) {
      setError(getErrorMessage(requestError, "读取 GitHub 验证状态失败"));
      reportError(requestError, {
        title: "读取 GitHub 验证状态失败",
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
      await submissionsApi.withdraw(submissionId, "投稿者从申请工作台撤回");
      await loadWorkspace(submissionId, true);
      onSubmissionChanged();
      setWithdrawOpen(false);
      notifySuccess("申请已撤回");
    } catch (withdrawError) {
      setError(getErrorMessage(withdrawError, "撤回申请失败"));
      reportError(withdrawError, {
        title: "撤回插件申请失败",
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
      notifySuccess("草稿已提交审核");
    } catch (submitError) {
      setError(getErrorMessage(submitError, "草稿提交失败"));
      reportError(submitError, {
        title: "草稿提交失败",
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
            <DialogTitle>{snapshot?.plugin_name ?? "申请详情"}</DialogTitle>
            <DialogDescription>插件投稿审核工作台</DialogDescription>
          </DialogHeader>
          <div className="flex h-full min-h-0 min-w-0 overflow-hidden">
            <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-800 bg-[#151524] md:flex">
              <div className="border-b border-slate-800 p-5">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-400/10 text-blue-300">
                  <GitBranch className="h-5 w-5" />
                </div>
                <div className="mt-4 truncate text-lg font-semibold text-white">
                  {snapshot?.plugin_name ?? "申请详情"}
                </div>
                <div className="mt-1 font-mono text-xs text-slate-500">
                  申请 #{submissionId} · Revision{" "}
                  {workspace?.overview.current_revision ?? "-"}
                </div>
              </div>
              <nav className="space-y-1 p-3">
                {nav.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => setSection(item.key)}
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
                  刷新当前状态
                </Button>
              </div>
            </aside>
            <div className="flex min-w-0 flex-1 flex-col">
              <header className="border-b border-slate-800 bg-[#121220] px-5 py-3 pr-14">
                <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant="outline"
                        className="border-amber-400/30 bg-amber-400/10 text-amber-200"
                      >
                        {statusLabel(submission)}
                      </Badge>
                      <span className="text-xs text-slate-500">
                        申请 #{submissionId}
                      </span>
                      <Badge
                        variant="outline"
                        className="border-blue-400/20 text-blue-200"
                      >
                        Revision {workspace?.overview.current_revision ?? "-"}
                      </Badge>
                    </div>
                    <h2 className="mt-2 break-words text-lg font-semibold text-white [overflow-wrap:anywhere]">
                      {snapshot?.plugin_name ??
                        fallbackSubmission?.current_snapshot?.plugin_name ??
                        "申请详情"}
                    </h2>
                  </div>
                  <div className="flex max-w-full flex-wrap items-center gap-2">
                    {submission?.status === "draft" && (
                      <Button
                        size="sm"
                        disabled={submittingDraft}
                        onClick={() => void submitDraft()}
                      >
                        <CheckCircle2 className="mr-2 h-4 w-4" />
                        {submittingDraft ? "正在提交草稿" : "继续提交草稿"}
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
                            查看已发布插件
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
                        撤回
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
                          仓库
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
                      onClick={() => setSection(item.key)}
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
                  左右滑动查看全部板块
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
                    正在加载申请工作台
                  </div>
                ) : !workspace ? (
                  <div className="flex h-full min-h-80 flex-col items-center justify-center text-center">
                    <AlertTriangle className="h-8 w-8 text-rose-300" />
                    <p className="mt-3 text-slate-300">申请详情暂时无法加载</p>
                    {submissionId && (
                      <Button
                        variant="outline"
                        className="mt-4"
                        onClick={() => void loadWorkspace(submissionId)}
                      >
                        重试
                      </Button>
                    )}
                  </div>
                ) : (
                  <div className="mx-auto min-w-0 max-w-6xl">
                    {section === "overview" && (
                      <WorkspaceOverview
                        workspace={workspace}
                        progress={progress}
                        onNavigate={setSection}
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
                        onSubmitRevision={() => setSection("revisions")}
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
            <AlertDialogTitle>确认撤回这条申请？</AlertDialogTitle>
            <AlertDialogDescription className="text-slate-400">
              撤回后申请会关闭，已有快照、验证证据和审核记录仍会保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={withdrawing}>
              继续保留
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={withdrawing}
              onClick={(event) => {
                event.preventDefault();
                void withdrawSubmission();
              }}
              className="bg-rose-600 hover:bg-rose-500"
            >
              {withdrawing ? "撤回中…" : "确认撤回"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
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
  const snapshot = workspace.submission.current_snapshot;
  const actionRequired = workspace.overview.action_required;
  const currentFeedbackCount = workspace.overview.current_feedback_action_count;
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
            当前状态
          </div>
          <h2 className="mt-2 text-2xl font-semibold text-white sm:text-3xl">
            {progress?.title ?? "正在读取审核状态"}
          </h2>
          <p className="mt-3 max-w-2xl text-sm leading-7 text-slate-300">
            {progress?.guidance ?? "状态载入后会给出下一步。"}
          </p>
          <div className="mt-5 flex flex-wrap gap-2">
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
                查看需要处理的内容
              </Button>
            ) : (
              <Badge
                variant="outline"
                className="border-blue-400/30 bg-blue-400/10 px-3 py-2 text-blue-200"
              >
                <Clock3 className="mr-2 h-4 w-4" />
                {progress?.actorLabel ?? "等待状态更新"}
              </Badge>
            )}
            <Button
              variant="ghost"
              className="text-slate-400"
              onClick={() => onNavigate("revisions")}
            >
              <GitCommitHorizontal className="mr-2 h-4 w-4" />
              查看当前提交
            </Button>
          </div>
        </section>
        <div className="grid gap-3 sm:grid-cols-3">
          <SummaryButton
            label="自动检查"
            value={
              workspace.overview.automatic_attention_count
                ? `${workspace.overview.automatic_attention_count} 项需关注`
                : "没有阻塞"
            }
            detail={`${workspace.automated_review.matrix?.checks.length ?? 0} 项检查`}
            icon={<Bot className="h-4 w-4" />}
            onClick={() => onNavigate("checks")}
            tone={
              workspace.overview.automatic_attention_count
                ? "warning"
                : "success"
            }
          />
          <SummaryButton
            label="审核意见"
            value={
              currentFeedbackCount
                ? `${currentFeedbackCount} 条当前待处理`
                : "暂无当前待办"
            }
            detail={
              nonCurrentFeedbackCount
                ? `${awaitingRecheckCount ? `${awaitingRecheckCount} 条待复核 · ` : ""}${nonCurrentFeedbackCount} 条非当前意见`
                : `共 ${workspace.feedback.length} 条审核记录`
            }
            icon={<MessageSquareText className="h-4 w-4" />}
            onClick={() => onNavigate("feedback")}
            tone={currentFeedbackCount ? "warning" : "neutral"}
          />
          <SummaryButton
            label="当前版本"
            value={`Revision ${workspace.overview.current_revision}`}
            detail={snapshot?.resolved_commit?.slice(0, 12) ?? "未锁定 commit"}
            icon={<GitBranch className="h-4 w-4" />}
            onClick={() => onNavigate("revisions")}
            tone="neutral"
          />
        </div>
        {workspace.overview.action_count > 0 ? (
          <section className="rounded-xl border border-slate-800 bg-[#131320]">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <h3 className="font-medium text-white">需要你处理</h3>
              <Badge
                variant="outline"
                className="border-amber-400/30 text-amber-200"
              >
                {workspace.overview.action_count} 项
              </Badge>
            </div>
            {workspace.overview.automatic_action_count > 0 && (
              <button
                type="button"
                onClick={() => onNavigate("checks")}
                className="flex w-full items-center gap-3 border-b border-slate-800 px-4 py-4 text-left hover:bg-slate-800/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400/60"
              >
                <FileCode2 className="h-5 w-5 text-rose-300" />
                <span className="flex-1 text-sm text-slate-200">
                  处理自动检查问题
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
                  处理人工审核意见
                </span>
                <ChevronRight className="h-4 w-4 text-slate-600" />
              </button>
            )}
          </section>
        ) : (
          <section className="rounded-xl border border-dashed border-slate-800 p-7 text-center">
            <CheckCircle2 className="mx-auto h-7 w-7 text-emerald-300" />
            <h3 className="mt-3 font-medium text-white">
              当前没有需要你处理的内容
            </h3>
            <p className="mt-2 text-sm text-slate-500">
              状态变化后，概览会自动聚合新的检查问题或审核意见。
            </p>
          </section>
        )}
      </div>
      <aside className="space-y-4">
        <section className="rounded-xl border border-slate-800 bg-[#151524] p-4">
          <div className="text-xs text-slate-500">当前由谁处理</div>
          <div className="mt-3 flex items-center gap-2 text-sm font-medium text-slate-100">
            {actionRequired ? (
              <UserRound className="h-4 w-4 text-amber-300" />
            ) : (
              <Clock3 className="h-4 w-4 text-blue-300" />
            )}
            {actionRequired
              ? "轮到你处理"
              : (progress?.actorLabel ?? "等待更新")}
          </div>
          <p className="mt-2 text-xs leading-5 text-slate-500">
            最后有效变化：
            {formatDateTime(workspace.overview.last_meaningful_at)}
          </p>
        </section>
        <section className="rounded-xl border border-slate-800 bg-[#151524] p-4">
          <h3 className="mb-4 text-sm font-medium text-white">本次审核目标</h3>
          <div className="space-y-4">
            <WorkspaceFact label="仓库" value={snapshot?.repo_url} copyable />
            <WorkspaceFact
              label="分支或标签"
              value={snapshot?.submitted_ref}
              mono
              copyable
            />
            <WorkspaceFact
              label="锁定 commit"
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
              打开当前 commit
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
        plugin_id: workspace.submission.current_snapshot?.plugin_slug,
      })
    : null;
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
  const canRetry =
    selected &&
    selected.execution_state === "idle" &&
    !presentation?.refreshRequiresRevision &&
    ["submitted", "in_review"].includes(workspace.submission.status);
  return (
    <div className="min-w-0 space-y-5">
      <section className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-xs font-medium uppercase tracking-[0.18em] text-blue-300">
            机器提供证据，不替代人工决定
          </div>
          <h2 className="mt-2 text-2xl font-semibold text-white">自动检查</h2>
          <p className="mt-2 text-sm text-slate-500">
            当前 Revision {workspace.overview.current_revision} · commit{" "}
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
            通过
          </Badge>
          {checks.some((check) => check.conclusion === "failed") && (
            <Badge
              variant="outline"
              className="border-rose-400/30 text-rose-300"
            >
              {checks.filter((check) => check.conclusion === "failed").length}{" "}
              未通过
            </Badge>
          )}
        </div>
      </section>
      {inheritsMetadataEvidence && (
        <div className="rounded-xl border border-blue-400/20 bg-blue-400/[0.05] px-4 py-3 text-sm leading-6 text-blue-100/80">
          当前 Revision 只修改了投稿信息，代码目标未变；这里沿用
          {evidenceSourceRevision
            ? ` Revision ${evidenceSourceRevision}`
            : "前一代码快照"}
          的同一 commit 验证证据。
          {isReadingEvidence
            ? " 当前已有新的证据读取任务进行中，完成后会更新结果。"
            : " 本次元数据更新没有重复运行检查。"}
        </div>
      )}
      <div className="flex flex-wrap gap-2 rounded-xl border border-slate-800 bg-[#151524] p-3">
        <label className="flex min-w-56 flex-1 items-center gap-2 rounded-lg border border-slate-700 bg-slate-950/50 px-3 focus-within:border-blue-400/60 focus-within:ring-2 focus-within:ring-blue-400/20">
          <Search className="h-4 w-4 text-slate-600" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索检查或诊断"
            className="h-9 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-600"
          />
        </label>
        <div className="flex rounded-lg bg-slate-950/50 p-1">
          <button
            type="button"
            onClick={() => setMode("attention")}
            className={`rounded-md px-3 py-1.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${mode === "attention" ? "bg-slate-700 text-white" : "text-slate-500"}`}
          >
            需要关注
          </button>
          <button
            type="button"
            onClick={() => setMode("all")}
            className={`rounded-md px-3 py-1.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 ${mode === "all" ? "bg-slate-700 text-white" : "text-slate-500"}`}
          >
            全部
          </button>
        </div>
      </div>
      {checks.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-800 p-9 text-center text-sm text-slate-500">
          当前还没有自动检查状态
        </div>
      ) : (
        <div className="grid min-h-[420px] min-w-0 gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
          <div className="space-y-2">
            {visible.map((check) => {
              const checkPresentation = presentVerificationCheck({
                ...check,
                plugin_id: workspace.submission.current_snapshot?.plugin_slug,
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
                    {check.required ? "审核必要项" : "可选增强"}
                  </p>
                </button>
              );
            })}
            {visible.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
                没有符合条件的检查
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
                  {selected.required ? "审核必要项" : "可选增强"}
                </Badge>
              </div>
              <h3 className="mt-4 text-xl font-semibold text-white">
                {presentation.label}
              </h3>
              <p className="mt-2 text-sm leading-6 text-slate-400">
                {presentation.summary}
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
                  {presentation.refreshRequiresRevision
                    ? "这是验证契约问题，不是代码扫描失败，因此没有结构化代码问题明细。"
                    : "当前结果没有结构化问题明细。"}
                </div>
              )}
              <VerificationDiagnosticGuide
                presentation={presentation}
                className="mt-5"
              />
              <div className="mt-5 flex flex-wrap gap-2">
                <Button
                  onClick={() =>
                    void copyText(
                      codingAgentContext(workspace, selected),
                      "已复制 Coding Agent 修复上下文",
                    )
                  }
                >
                  <Copy className="mr-2 h-4 w-4" />
                  复制给 Coding Agent
                </Button>
                <Button
                  variant="outline"
                  disabled={!canRetry || requestingCheck !== null}
                  onClick={() => void onRequestCheck(selected)}
                >
                  <RefreshCw
                    className={`mr-2 h-4 w-4 ${requestingCheck === selected.check_id ? "animate-spin" : ""}`}
                  />
                  {presentation.refreshLabel}
                </Button>
                {selected.details_url && (
                  <Button asChild variant="outline">
                    <a
                      href={selected.details_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <ExternalLink className="mr-2 h-4 w-4" />
                      打开 Actions
                    </a>
                  </Button>
                )}
              </div>
              <details className="mt-6 border-t border-slate-800 pt-4">
                <summary className="cursor-pointer text-xs text-slate-500">
                  技术证据与原始结果
                </summary>
                <div className="mt-3 grid gap-3 sm:grid-cols-3">
                  <WorkspaceFact
                    label="Check ID"
                    value={selected.check_id}
                    mono
                  />
                  <WorkspaceFact
                    label="最后读取"
                    value={formatDateTime(selected.last_checked_at)}
                  />
                  <WorkspaceFact
                    label="运行次数"
                    value={`${selected.attempt_count ?? 0}/${selected.max_attempts ?? 1}`}
                  />
                </div>
              </details>
            </section>
          )}
        </div>
      )}
      {workspace.automated_review.finding_diff && (
        <details className="rounded-xl border border-slate-800 p-4">
          <summary className="cursor-pointer text-sm text-slate-400">
            查看相对上一 Revision 的检查变化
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

function WorkspaceFeedback({
  workspace,
  onSubmitRevision,
}: {
  workspace: SubmissionWorkspace;
  onSubmitRevision: () => void;
}) {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SubmissionFeedbackMode>("current");
  const [selectedId, setSelectedId] = useState(
    workspace.feedback.find((item) => !item.is_resolved)?.id ??
      workspace.feedback[0]?.id ??
      0,
  );
  const searchableFeedback = workspace.feedback.map((item) => {
    return {
      ...item,
      is_current_action: item.actionable,
      search_text: [
        `Revision ${item.revision_number}`,
        severityMeta[item.severity].label,
        targetAreaLabels[item.target_area],
        feedbackDispositionMeta[item.disposition].label,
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
  const selected = visible.find((item) => item.id === selectedId) ?? visible[0];
  const selectedIsCurrentReviewTarget = Boolean(
    selected &&
    selected.snapshot_id === workspace.submission.current_snapshot_id &&
    selected.case_id === workspace.submission.current_review_case_id,
  );
  const selectedIsCurrentAction = Boolean(selected?.actionable);
  return (
    <div className="space-y-5">
      <section>
        <div className="text-xs font-medium uppercase tracking-[0.18em] text-violet-300">
          结构化审核意见，不与系统日志混排
        </div>
        <h2 className="mt-2 text-2xl font-semibold text-white">审核意见</h2>
        <p className="mt-2 text-sm text-slate-500">
          意见会关联到提出时的 Revision，并保留解决状态。
        </p>
      </section>
      <div className="flex flex-wrap gap-2 rounded-xl border border-slate-800 bg-[#151524] p-3">
        <label className="flex min-w-56 flex-1 items-center gap-2 rounded-lg border border-slate-700 bg-slate-950/50 px-3 focus-within:border-violet-400/60 focus-within:ring-2 focus-within:ring-violet-400/20">
          <Search className="h-4 w-4 text-slate-600" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索意见、文件或内容"
            className="h-9 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-600"
          />
        </label>
        <div className="flex max-w-full overflow-x-auto rounded-lg bg-slate-950/50 p-1">
          {(
            [
              ["current", `待处理 ${feedbackCounts.current}`],
              ["awaiting_recheck", `待复核 ${feedbackCounts.awaiting_recheck}`],
              ["resolved", `已解决 ${feedbackCounts.resolved}`],
              ["historical", `历史 ${feedbackCounts.historical}`],
              ["all", `全部 ${workspace.feedback.length}`],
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
      {workspace.feedback.length === 0 ? (
        <section className="rounded-2xl border border-dashed border-slate-800 p-9 text-center">
          <MessageSquareText className="mx-auto h-8 w-8 text-slate-600" />
          <h3 className="mt-4 font-medium text-white">审核员尚未提出意见</h3>
        </section>
      ) : (
        <div className="grid min-h-[430px] gap-4 lg:grid-cols-[350px_minmax(0,1fr)]">
          <div className="space-y-2">
            {visible.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setSelectedId(item.id)}
                className={`w-full rounded-xl border p-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400/60 ${selected?.id === item.id ? "border-violet-400/40 bg-violet-400/[0.06]" : "border-slate-800 bg-[#151524] hover:border-slate-700"}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-slate-500">
                    Revision {item.revision_number} ·{" "}
                    {targetAreaLabels[item.target_area]}
                  </span>
                  <Badge
                    variant="outline"
                    className={
                      feedbackDispositionMeta[item.disposition].className
                    }
                  >
                    {feedbackDispositionMeta[item.disposition].label}
                  </Badge>
                </div>
                <p className="mt-3 line-clamp-3 text-sm leading-6 text-slate-200">
                  {item.body}
                </p>
                <p className="mt-2 font-mono text-[11px] text-slate-600">
                  {item.target_ref ?? "未指定文件"}
                </p>
              </button>
            ))}
            {visible.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
                没有符合条件的意见
              </div>
            )}
          </div>
          {selected && (
            <section className="rounded-xl border border-slate-800 bg-[#151524] p-5">
              <div className="flex flex-wrap items-center gap-2">
                <UserRound className="h-4 w-4 text-violet-300" />
                <span className="text-xs text-slate-500">
                  Market 审核员 · {formatDateTime(selected.created_at)} ·
                  Revision {selected.revision_number}
                </span>
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Badge
                  variant="outline"
                  className={
                    feedbackDispositionMeta[selected.disposition].className
                  }
                >
                  {feedbackDispositionMeta[selected.disposition].label}
                </Badge>
                <Badge
                  variant="outline"
                  className={severityMeta[selected.severity].className}
                >
                  {severityMeta[selected.severity].label}
                </Badge>
                <Badge variant="outline">
                  {targetAreaLabels[selected.target_area]}
                </Badge>
                {selected.target_ref && (
                  <Badge variant="outline" className="font-mono">
                    {selected.target_ref}
                  </Badge>
                )}
              </div>
              <p className="mt-5 whitespace-pre-wrap text-sm leading-7 text-slate-300">
                {selected.body}
              </p>
              {selectedIsCurrentAction &&
                workspace.submission.status !== "closed" && (
                  <div className="mt-6">
                    <Button
                      onClick={onSubmitRevision}
                      className="bg-violet-500 text-white hover:bg-violet-400"
                    >
                      <GitCommitHorizontal className="mr-2 h-4 w-4" />
                      提交修复说明和新 Revision
                    </Button>
                    <p className="mt-2 text-xs text-slate-600">
                      直接回复审核员的对话能力暂未开放；更新说明会随 Revision
                      保留。
                    </p>
                  </div>
                )}
              {!selected.is_resolved && !selectedIsCurrentAction && (
                <div className="mt-6 rounded-lg border border-slate-800 bg-slate-950/40 p-3 text-xs leading-5 text-slate-500">
                  {selected.disposition === "awaiting_recheck"
                    ? `你已通过 Revision ${selected.superseded_by_revision ?? workspace.overview.current_revision} 提交修复；该意见正在等待后续复核，不再计入当前待办。`
                    : !selectedIsCurrentReviewTarget
                      ? "这是历史 Revision 或历史审核轮次的未解决记录，继续保留供追溯；当前不要求你再次提交版本。"
                      : workspace.submission.status === "closed"
                        ? "这是当前版本审核结论中保留的意见。该申请已经关闭，不能在这里继续提交 Revision；如需继续修改，请按最终结论准备后续申请。"
                        : "这是当前审核轮次的记录，但现在没有要求你提交新版本；请等待审核员确认或更新处理状态。"}
                </div>
              )}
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
      setError(revisionValidation.issues[0] ?? "请检查 Revision 信息");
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
      notifySuccess("新 Revision 已提交");
    } catch (submitError) {
      refreshAfterConflict = normalizeError(submitError).status === 409;
      setError(getErrorMessage(submitError, "提交更新失败"));
      reportError(submitError, {
        title: refreshAfterConflict ? "申请状态已变化" : "提交申请更新失败",
        userMessage: refreshAfterConflict
          ? "已为你刷新到最新 Revision，请确认后重新提交。"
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
            修复过程留在同一个申请中
          </div>
          <h2 className="mt-2 text-2xl font-semibold text-white">版本更新</h2>
          <p className="mt-2 text-sm text-slate-500">
            每个 Revision 锁定一个 commit，审核意见和处理结果继续保留。
          </p>
        </div>
        {workspace.submission.status !== "closed" && (
          <Button onClick={() => setFormOpen((value) => !value)}>
            {formOpen ? "收起提交表单" : "提交新 Revision"}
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
                本地修复并运行项目检查
              </li>
              <li className="rounded-lg border border-slate-800 bg-slate-950/30 p-3">
                <span className="mr-2 text-blue-300">2</span>
                commit 并 push 到远端仓库
              </li>
              <li className="rounded-lg border border-slate-800 bg-slate-950/30 p-3">
                <span className="mr-2 text-blue-300">3</span>
                填入新的完整 SHA 并提交
              </li>
            </ol>
          ) : (
            <div className="mb-5 rounded-lg border border-slate-800 bg-slate-950/30 p-3 text-xs leading-5 text-slate-400">
              可以只更新简介或开源协议；纯投稿信息更新会沿用当前
              commit，且不会重新触发自动检查。
            </div>
          )}
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2 md:col-span-2">
              <Label htmlFor="workspace-revision-note">修复说明</Label>
              <Textarea
                id="workspace-revision-note"
                value={form.note}
                onChange={(event) =>
                  setForm((value) => ({ ...value, note: event.target.value }))
                }
                placeholder="说明处理了哪些检查问题和审核意见"
                className="min-h-20 border-slate-700 bg-slate-950/50"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="workspace-revision-ref">分支或标签</Label>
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
                commit（代码更新时填写新 SHA）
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
              同时更新简介或开源协议
            </summary>
            <div className="mt-4 grid gap-4 md:grid-cols-[minmax(0,1fr)_220px]">
              <div className="space-y-2">
                <Label htmlFor="workspace-revision-description">插件简介</Label>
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
                <Label htmlFor="workspace-revision-license">开源协议</Label>
                <Input
                  id="workspace-revision-license"
                  value={form.license_name}
                  onChange={(event) =>
                    setForm((value) => ({
                      ...value,
                      license_name: event.target.value,
                    }))
                  }
                  placeholder="例如 MIT"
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
              {submitting ? "提交中…" : "确认提交新 Revision"}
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
                    Revision {revision.snapshot.revision_number}
                    {index === 0 ? " · 当前审核版本" : ""}
                  </h3>
                  <div className="mt-1 flex min-w-0 items-center gap-1">
                    <p className="min-w-0 break-all font-mono text-xs text-slate-500">
                      {revision.snapshot.resolved_commit ?? "未锁定 commit"}
                    </p>
                    {revision.snapshot.resolved_commit && (
                      <button
                        type="button"
                        onClick={() =>
                          void copyText(
                            revision.snapshot.resolved_commit ?? "",
                            `已复制 Revision ${revision.snapshot.revision_number} commit`,
                          )
                        }
                        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-slate-500 hover:bg-slate-800 hover:text-blue-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60"
                        aria-label={`复制 Revision ${revision.snapshot.revision_number} commit`}
                        title="复制 commit"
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
                          aria-label={`打开 Revision ${revision.snapshot.revision_number} commit`}
                          title="打开 commit"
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
                    {revision.review_status === "open" ? "审核中" : "已结束"}
                  </Badge>
                )}
                {revision.unresolved_feedback_count > 0 && (
                  <Badge
                    variant="outline"
                    className="border-amber-400/30 text-amber-200"
                  >
                    {revision.unresolved_feedback_count} 项未解决
                  </Badge>
                )}
              </div>
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-3">
              <WorkspaceFact
                label="提交 ref"
                value={revision.snapshot.submitted_ref}
                mono
              />
              <WorkspaceFact
                label="提交时间"
                value={formatDateTime(revision.snapshot.created_at)}
              />
              <WorkspaceFact
                label="审核结论"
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
        <div className="text-xs font-medium uppercase tracking-[0.18em] text-slate-500">
          用于追溯和排障，不冒充开发任务
        </div>
        <h2 className="mt-2 text-2xl font-semibold text-white">活动记录</h2>
        <p className="mt-2 text-sm text-slate-500">
          原始事件由 Market 完整保留；重复且结果未变化的事件按规则合并。
          {workspace.activity.has_more &&
            ` 当前展示最近 ${workspace.activity.raw_count} 条。`}
        </p>
      </section>
      <div className="space-y-3 rounded-xl border border-slate-800 bg-[#151524] p-3">
        <label className="flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-950/50 px-3 focus-within:border-blue-400/60 focus-within:ring-2 focus-within:ring-blue-400/20">
          <Search className="h-4 w-4 text-slate-600" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索描述、commit、Revision 或操作人"
            className="h-10 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-slate-600"
          />
        </label>
        <div className="flex flex-wrap gap-1">
          {(
            [
              ["important", "重要变化"],
              ["mine", "与我有关"],
              ["system", "系统排障"],
              ["all", workspace.activity.has_more ? "本页全部" : "全部记录"],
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
          <span>显示 {groups.length} 组记录</span>
          <span>
            底层原始事件 {workspace.activity.raw_count} /{" "}
            {workspace.activity.total_raw_count} 条
          </span>
        </div>
        {workspace.activity.has_more && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-amber-500/20 bg-amber-500/[0.04] px-4 py-3 text-xs leading-5 text-amber-200/80">
            <span>
              更早记录尚未载入，因此当前搜索和过滤只覆盖已加载的{" "}
              {workspace.activity.raw_count} 条；完整历史仍保存在 Market。
            </span>
            <button
              type="button"
              disabled={loadingOlder}
              onClick={onLoadOlder}
              className="shrink-0 rounded-lg border border-amber-400/20 px-3 py-1.5 font-medium text-amber-100 transition hover:bg-amber-400/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60 disabled:cursor-wait disabled:opacity-60"
            >
              {loadingOlder ? "正在加载…" : "加载更早记录"}
            </button>
          </div>
        )}
        {preset === "important" && foldedCount > 0 && (
          <button
            type="button"
            onClick={() => setPreset("system")}
            className="flex w-full items-center justify-between border-b border-slate-800 bg-blue-400/[0.025] px-4 py-3 text-left text-xs text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400/60"
          >
            <span>
              <span className="text-blue-300">
                {foldedCount} 条技术活动已弱化
              </span>
              ，它们没有单独形成开发任务
            </span>
            <span className="flex items-center gap-1 text-blue-300">
              查看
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
                        {group.raw_count > 1 ? `（${group.raw_count} 次）` : ""}
                      </h3>
                      <p className="mt-1 text-xs leading-5 text-slate-500">
                        {presentation.description ??
                          presentation.nextActorLabel ??
                          "状态已记录"}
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
                        ? "收起原始事件"
                        : `展开 ${group.raw_count} 条原始事件`}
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
                                "状态已记录"}
                            </p>
                            <div className="mt-1 flex flex-wrap gap-x-3 font-mono text-slate-600">
                              <span>{raw.id}</span>
                              {raw.check_id && <span>{raw.check_id}</span>}
                              {raw.outcome && <span>结果 {raw.outcome}</span>}
                              {raw.finding_count != null && (
                                <span>{raw.finding_count} 项发现</span>
                              )}
                              {raw.next_actor && (
                                <span>下一方 {raw.next_actor}</span>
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
            没有符合当前过滤条件的记录
          </div>
        )}
      </div>
    </div>
  );
}
