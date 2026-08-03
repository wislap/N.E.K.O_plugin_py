import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Calendar,
  CheckCircle,
  ChevronDown,
  Clock,
  Eye,
  ExternalLink,
  Github,
  MessageSquare,
  Package,
  Plus,
  RefreshCw,
  ShieldOff,
  Trash2,
  TriangleAlert,
  XCircle
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { ReviewFindingDiffPanel } from '@/components/review/ReviewFindingDiffPanel';
import { ReviewTimeline } from '@/components/review/ReviewTimeline';
import type { ReviewFindingDiff } from '@/services/reviewFindingDiff';
import type { ReviewTimelineItem } from '@/services/reviewTimeline';
import {
  submissionsApi,
  type PluginSubmission,
  type PluginSubmissionDetail,
  type SubmissionReviewCheck,
  type SubmissionReviewComment,
  type SubmissionReviewFinding,
} from '@/services/submissions';
import { authRoute, currentMarketPath } from '@/services/oauth';
import { listContainer, softReveal } from '@/lib/animations';
import { isDebugAuthEnabled } from '@/lib/debug';
import { getErrorMessage, reportError } from '@/lib/error-reporting';
import {
  githubActionsUrl,
  isDegradedPluginVerification,
  latestSubmissionFindings,
  presentVerificationCheck,
  presentSubmissionReviewProgress,
} from '@/lib/submission-review-presentation';

const statusMeta: Record<string, { label: string; className: string; icon: typeof Clock }> = {
  draft: {
    label: '草稿',
    className: 'border-slate-500/20 bg-slate-500/10 text-slate-300',
    icon: Clock
  },
  submitted: {
    label: '已提交',
    className: 'border-yellow-500/20 bg-yellow-500/10 text-yellow-300',
    icon: Clock
  },
  in_review: {
    label: '人工审核中',
    className: 'border-blue-500/20 bg-blue-500/10 text-blue-300',
    icon: Clock
  },
  closed_approved: {
    label: '已通过',
    className: 'border-green-500/20 bg-green-500/10 text-green-300',
    icon: CheckCircle
  },
  closed_rejected: {
    label: '已拒绝',
    className: 'border-red-500/20 bg-red-500/10 text-red-300',
    icon: XCircle
  },
  closed: {
    label: '已关闭',
    className: 'border-slate-500/20 bg-slate-500/10 text-slate-300',
    icon: ShieldOff
  }
};

const severityMeta: Record<SubmissionReviewComment['severity'], { label: string; className: string; rank: number }> = {
  critical: { label: '必须修复', className: 'border-red-500/30 bg-red-500/10 text-red-300', rank: 0 },
  major: { label: '重要问题', className: 'border-orange-500/30 bg-orange-500/10 text-orange-300', rank: 1 },
  minor: { label: '一般建议', className: 'border-blue-500/30 bg-blue-500/10 text-blue-300', rank: 2 },
  nitpick: { label: '细节建议', className: 'border-slate-500/30 bg-slate-500/10 text-slate-300', rank: 3 }
};

const targetAreaLabels: Record<SubmissionReviewComment['target_area'], string> = {
  ownership: '所有权',
  metadata: '元数据',
  code: '代码',
  security: '安全',
  packaging: '打包',
  license: '协议',
  docs: '文档',
  release: '发布',
  other: '其他'
};

function formatDate(value?: string | null) {
  if (!value) {
    return '-';
  }

  return new Date(value).toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit'
  });
}

function formatDateTime(value?: string | null) {
  if (!value) return null;
  return new Date(value).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function automatedCheckToneClass(
  tone: ReturnType<typeof presentVerificationCheck>['tone']
) {
  if (tone === 'success') return 'border-emerald-500/20 bg-emerald-500/5';
  if (tone === 'warning') return 'border-amber-500/20 bg-amber-500/5';
  if (tone === 'danger') return 'border-red-500/20 bg-red-500/5';
  if (tone === 'info') return 'border-blue-500/20 bg-blue-500/5';
  return 'border-slate-800 bg-slate-950/40';
}

function submissionStatusKey(submission: PluginSubmission) {
  if (submission.status !== 'closed') {
    return submission.status;
  }
  if (submission.decision === 'approved') return 'closed_approved';
  if (submission.decision === 'rejected') return 'closed_rejected';
  return 'closed';
}

function severityClass(severity: SubmissionReviewComment['severity']) {
  return severityMeta[severity].className;
}

export function MyPlugins() {
  const location = useLocation();
  const navigate = useNavigate();
  const searchParams = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const highlightedSubmissionId = Number(searchParams.get('submission') ?? 0);
  const [submissions, setSubmissions] = useState<PluginSubmission[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState('');
  const [activeView, setActiveView] = useState<'submissions' | 'published'>('submissions');
  const [selectedDetailId, setSelectedDetailId] = useState<number | null>(null);
  const [submissionDetail, setSubmissionDetail] = useState<PluginSubmissionDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [revisionOpen, setRevisionOpen] = useState(false);
  const [revisionMoreOpen, setRevisionMoreOpen] = useState(false);
  const [revisionSubmitting, setRevisionSubmitting] = useState(false);
  const [automatedFindings, setAutomatedFindings] = useState<SubmissionReviewFinding[]>([]);
  const [automatedChecks, setAutomatedChecks] = useState<SubmissionReviewCheck[]>([]);
  const [findingDiff, setFindingDiff] = useState<ReviewFindingDiff | null>(null);
  const [findingDiffError, setFindingDiffError] = useState(false);
  const [reviewTimeline, setReviewTimeline] = useState<ReviewTimelineItem[]>([]);
  const [timelineLoading, setTimelineLoading] = useState(false);
  const [timelineError, setTimelineError] = useState(false);
  const [reviewRefreshing, setReviewRefreshing] = useState(false);
  const [verificationRequestingCheck, setVerificationRequestingCheck] = useState<string | null>(null);
  const [withdrawOpen, setWithdrawOpen] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const autoOpenedSubmissionId = useRef<number | null>(null);
  const detailRequestGeneration = useRef(0);
  const [revisionForm, setRevisionForm] = useState({
    description: '',
    submitted_ref: '',
    resolved_commit: '',
    license_name: '',
    note: ''
  });

  useEffect(() => {
    const token = localStorage.getItem('token');
    if (!token && !isDebugAuthEnabled) {
      navigate(authRoute('login', currentMarketPath(location)), { replace: true });
      return;
    }

    let isMounted = true;

    async function fetchSubmissions() {
      try {
        setIsLoading(true);
        setErrorMessage('');
        const data = await submissionsApi.mine();
        if (isMounted) {
          setSubmissions(data.items);
        }
      } catch (error) {
        if (isMounted) {
          setErrorMessage(getErrorMessage(error, '我的插件加载失败'));
        }
        reportError(error, {
          title: '我的插件加载失败',
          context: {
            module: 'myPlugins',
            action: 'submissionsMine'
          }
        });
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    fetchSubmissions();

    return () => {
      isMounted = false;
    };
  }, [location, navigate]);

  const stats = useMemo(() => ({
    total: submissions.length,
    pending: submissions.filter((submission) => submission.status === 'submitted' || submission.status === 'in_review').length,
    approved: submissions.filter((submission) => submission.decision === 'approved').length,
    rejected: submissions.filter((submission) => submission.decision === 'rejected').length
  }), [submissions]);

  const publishedSubmissions = useMemo(
    () => submissions.filter((submission) => submission.plugin_id && submission.decision === 'approved'),
    [submissions]
  );
  const visibleSubmissions = activeView === 'published' ? publishedSubmissions : submissions;

  const loadAutomatedReview = useCallback(async (
    submissionId: number,
    snapshotId: number,
    reportFailures = true,
    isCurrent: () => boolean = () => true
  ) => {
    setFindingDiffError(false);
    const [matrixResult, evidenceResult, findingDiffResult] = await Promise.allSettled([
      submissionsApi.checkMatrix(submissionId, snapshotId),
      submissionsApi.evidence(submissionId, snapshotId),
      submissionsApi.findingDiff(submissionId, snapshotId),
    ]);
    if (!isCurrent()) return;
    if (matrixResult.status === 'fulfilled') {
      setAutomatedChecks(matrixResult.value.checks);
    } else if (reportFailures) {
      reportError(matrixResult.reason, {
        title: 'GitHub 验证状态加载失败',
        userMessage: '申请状态已载入，但暂时无法显示 GitHub Actions 验证状态。',
        context: {
          module: 'myPlugins',
          action: 'submissionCheckMatrix',
          submissionId,
          snapshotId,
        },
      });
    }
    if (evidenceResult.status === 'fulfilled') {
      setAutomatedFindings(latestSubmissionFindings(evidenceResult.value.runs));
    } else if (reportFailures) {
      reportError(evidenceResult.reason, {
        title: '验证证据明细加载失败',
        userMessage: '申请状态已载入，但暂时无法显示具体检查项。',
        context: {
          module: 'myPlugins',
          action: 'submissionEvidence',
          submissionId,
          snapshotId,
        },
      });
    }
    if (findingDiffResult.status === 'fulfilled') {
      setFindingDiff(findingDiffResult.value);
    } else {
      setFindingDiff(null);
      setFindingDiffError(true);
      if (reportFailures) {
        reportError(findingDiffResult.reason, {
          title: 'Revision 检查变化加载失败',
          userMessage: '当前检查结果可用，但暂时无法比较前后 Revision。',
          context: {
            module: 'myPlugins',
            action: 'submissionFindingDiff',
            submissionId,
            snapshotId,
          },
        });
      }
    }
  }, []);

  const loadReviewTimeline = useCallback(async (
    submissionId: number,
    reportFailures = true,
    isCurrent: () => boolean = () => true
  ) => {
    setTimelineLoading(true);
    setTimelineError(false);
    try {
      const timeline = await submissionsApi.timeline(submissionId);
      if (!isCurrent()) return;
      setReviewTimeline(timeline);
    } catch (error) {
      if (!isCurrent()) return;
      setTimelineError(true);
      if (reportFailures) {
        reportError(error, {
          title: '审核时间线加载失败',
          userMessage: '申请详情已载入，但暂时无法显示完整处理记录。',
          context: {
            module: 'myPlugins',
            action: 'submissionTimeline',
            submissionId,
          },
        });
      }
    } finally {
      if (isCurrent()) setTimelineLoading(false);
    }
  }, []);

  const openSubmissionDetail = useCallback(async (submissionId: number) => {
    const generation = ++detailRequestGeneration.current;
    const isCurrent = () => detailRequestGeneration.current === generation;
    setSelectedDetailId(submissionId);
    setReviewRefreshing(false);
    setDetailLoading(true);
    setDetailError('');
    setSubmissionDetail(null);
    setAutomatedFindings([]);
    setAutomatedChecks([]);
    setFindingDiff(null);
    setFindingDiffError(false);
    setReviewTimeline([]);
    setTimelineLoading(true);
    setTimelineError(false);

    try {
      const detail = await submissionsApi.detail(submissionId);
      if (!isCurrent()) return;
      setSubmissionDetail(detail);
      await Promise.all([
        loadReviewTimeline(submissionId, true, isCurrent),
        detail.current_snapshot_id
          ? loadAutomatedReview(
              submissionId,
              detail.current_snapshot_id,
              true,
              isCurrent
            )
          : Promise.resolve(),
      ]);
      if (!isCurrent()) return;
      setRevisionForm({
        description: detail.current_snapshot?.description ?? '',
        submitted_ref: detail.current_snapshot?.submitted_ref ?? '',
        resolved_commit: detail.current_snapshot?.resolved_commit ?? '',
        license_name: detail.current_snapshot?.license_name ?? '',
        note: ''
      });
      setRevisionOpen(false);
      setRevisionMoreOpen(false);
    } catch (error) {
      if (!isCurrent()) return;
      setTimelineLoading(false);
      setDetailError(getErrorMessage(error, '申请详情加载失败'));
      reportError(error, {
        title: '申请详情加载失败',
        context: {
          module: 'myPlugins',
          action: 'submissionDetail',
          submissionId
        }
      });
    } finally {
      if (isCurrent()) setDetailLoading(false);
    }
  }, [loadAutomatedReview, loadReviewTimeline]);

  useEffect(() => {
    if (
      isLoading
      || !highlightedSubmissionId
      || autoOpenedSubmissionId.current === highlightedSubmissionId
      || !submissions.some((submission) => submission.id === highlightedSubmissionId)
    ) {
      return;
    }
    autoOpenedSubmissionId.current = highlightedSubmissionId;
    void openSubmissionDetail(highlightedSubmissionId);
  }, [highlightedSubmissionId, isLoading, openSubmissionDetail, submissions]);

  const refreshSelectedReview = useCallback(async (
    submissionId: number,
    reportFailures = true
  ) => {
    const generation = ++detailRequestGeneration.current;
    const isCurrent = () => detailRequestGeneration.current === generation;
    setReviewRefreshing(true);
    try {
      const detail = await submissionsApi.detail(submissionId);
      if (!isCurrent()) return;
      setSubmissionDetail(detail);
      setSubmissions((items) => items.map((item) => (
        item.id === detail.id ? detail : item
      )));
      if (detail.current_snapshot_id) {
        await Promise.all([
          loadAutomatedReview(
            submissionId,
            detail.current_snapshot_id,
            reportFailures,
            isCurrent
          ),
          loadReviewTimeline(submissionId, reportFailures, isCurrent),
        ]);
      } else {
        setAutomatedChecks([]);
        setAutomatedFindings([]);
        setFindingDiff(null);
        await loadReviewTimeline(submissionId, reportFailures, isCurrent);
      }
    } catch (error) {
      if (reportFailures && isCurrent()) {
        setDetailError(getErrorMessage(error, 'GitHub 验证状态刷新失败'));
        reportError(error, {
          title: 'GitHub 验证状态刷新失败',
          context: {
            module: 'myPlugins',
            action: 'refreshSubmissionReview',
            submissionId,
          },
        });
      }
    } finally {
      if (isCurrent()) setReviewRefreshing(false);
    }
  }, [loadAutomatedReview, loadReviewTimeline]);

  const hasActiveAutomatedCheck = submissionDetail?.review_progress?.phase === 'checking'
    || automatedChecks.some((check) => (
      check.execution_state === 'queued' || check.execution_state === 'running'
    ));

  const requestVerificationRead = useCallback(async (
    submissionId: number,
    snapshotId: number,
    checkId: string
  ) => {
    setVerificationRequestingCheck(checkId);
    setDetailError('');
    try {
      const matrix = await submissionsApi.enqueueCheck(submissionId, snapshotId, checkId);
      setAutomatedChecks(matrix.checks);
      await refreshSelectedReview(submissionId, false);
    } catch (error) {
      setDetailError(getErrorMessage(error, '读取 GitHub 验证状态失败'));
      reportError(error, {
        title: '读取 GitHub 验证状态失败',
        context: {
          module: 'myPlugins',
          action: 'requestSubmissionVerificationRead',
          submissionId,
          snapshotId,
          checkId,
        },
      });
    } finally {
      setVerificationRequestingCheck(null);
    }
  }, [refreshSelectedReview]);

  useEffect(() => {
    if (!selectedDetailId || !hasActiveAutomatedCheck) return;
    let canceled = false;
    let timer = window.setTimeout(async function refresh() {
      await refreshSelectedReview(selectedDetailId, false);
      if (!canceled) {
        timer = window.setTimeout(refresh, 3000);
      }
    }, 3000);
    return () => {
      canceled = true;
      window.clearTimeout(timer);
    };
  }, [hasActiveAutomatedCheck, refreshSelectedReview, selectedDetailId]);

  const selectedSubmission = submissions.find((submission) => submission.id === selectedDetailId) ?? null;
  const detailFallbackSnapshot = selectedSubmission?.current_snapshot ?? null;
  const detailSnapshot = submissionDetail?.current_snapshot ?? detailFallbackSnapshot;
  const detailStatusMeta = statusMeta[submissionStatusKey(submissionDetail ?? selectedSubmission ?? { status: 'submitted' } as PluginSubmission)] ?? statusMeta.submitted;
  const detailComments = useMemo(() => {
    const comments = submissionDetail?.review_cases.flatMap((reviewCase) => reviewCase.comments) ?? [];
    return [...comments].sort((left, right) => {
      if (left.is_resolved !== right.is_resolved) {
        return left.is_resolved ? 1 : -1;
      }
      return severityMeta[left.severity].rank - severityMeta[right.severity].rank;
    });
  }, [submissionDetail?.review_cases]);
  const pendingComments = detailComments.filter((comment) => !comment.is_resolved);
  const resolvedComments = detailComments.filter((comment) => comment.is_resolved);
  const canSubmitRevision = Boolean(submissionDetail && submissionDetail.status !== 'closed');
  const canWithdraw = Boolean(submissionDetail && submissionDetail.status !== 'closed');
  const currentRevision = detailSnapshot?.revision_number ?? submissionDetail?.snapshots.length ?? 1;
  const progressPresentation = submissionDetail?.review_progress
    ? presentSubmissionReviewProgress({
        ...submissionDetail.review_progress,
        findings: automatedFindings,
        diagnostic_code: automatedChecks.find((check) => check.check_id === 'plugin.verify')?.diagnostic_code,
      })
    : null;
  const statusGuide = (() => {
    if (!submissionDetail) {
      return { title: '正在读取申请', description: '稍等片刻，系统正在载入最新状态。' };
    }
    if (submissionDetail.status === 'submitted') {
      return { title: '等待审核', description: '申请已进入队列，审核员会基于当前快照继续处理。' };
    }
    if (submissionDetail.status === 'in_review') {
      return pendingComments.length > 0
        ? { title: '请处理审核意见', description: '优先处理未解决的必须修复和重要问题，完成后提交更新快照。' }
        : { title: '审核中', description: '当前没有待处理意见，请等待审核员给出结论。' };
    }
    if (submissionDetail.decision === 'approved') {
      return { title: '已通过', description: '申请已发布为市场插件。' };
    }
    if (submissionDetail.decision === 'rejected') {
      return { title: '未通过', description: '查看审核意见后，可以准备新的申请或联系审核员确认原因。' };
    }
    return { title: '已关闭', description: '这条申请已经归档。' };
  })();

  const updateRevisionField = (field: keyof typeof revisionForm, value: string) => {
    setRevisionForm((current) => ({ ...current, [field]: value }));
  };

  const submitRevision = async () => {
    if (!submissionDetail) return;
    const generation = ++detailRequestGeneration.current;
    const isCurrent = () => detailRequestGeneration.current === generation;
    setReviewRefreshing(false);
    setRevisionSubmitting(true);
    try {
      const detail = await submissionsApi.createRevision(submissionDetail.id, {
        description: revisionForm.description.trim() || null,
        submitted_ref: revisionForm.submitted_ref.trim() || null,
        resolved_commit: revisionForm.resolved_commit.trim() || null,
        license_name: revisionForm.license_name.trim() || null,
        note: revisionForm.note.trim() || null
      });
      setSubmissions((items) => items.map((item) => (item.id === detail.id ? detail : item)));
      if (!isCurrent()) return;
      setSubmissionDetail(detail);
      setAutomatedFindings([]);
      setAutomatedChecks([]);
      if (detail.current_snapshot_id) {
        await Promise.all([
          loadAutomatedReview(
            detail.id,
            detail.current_snapshot_id,
            false,
            isCurrent
          ),
          loadReviewTimeline(detail.id, false, isCurrent),
        ]);
      } else {
        await loadReviewTimeline(detail.id, false, isCurrent);
      }
      if (!isCurrent()) return;
      setRevisionOpen(false);
      setRevisionMoreOpen(false);
      setRevisionForm((current) => ({ ...current, note: '' }));
    } catch (error) {
      setDetailError(getErrorMessage(error, '提交更新失败'));
      reportError(error, {
        title: '提交申请更新失败',
        context: {
          module: 'myPlugins',
          action: 'createRevision',
          submissionId: submissionDetail.id
        }
      });
    } finally {
      setRevisionSubmitting(false);
    }
  };

  const withdrawSubmission = async () => {
    if (!submissionDetail) return;
    const generation = ++detailRequestGeneration.current;
    const isCurrent = () => detailRequestGeneration.current === generation;
    setReviewRefreshing(false);
    setWithdrawing(true);
    setDetailError('');
    try {
      const withdrawn = await submissionsApi.withdraw(
        submissionDetail.id,
        '投稿者从“我的插件申请”撤回'
      );
      const detail = {
        ...submissionDetail,
        ...withdrawn,
      };
      setSubmissions((items) => items.map((item) => (
        item.id === withdrawn.id ? withdrawn : item
      )));
      if (!isCurrent()) return;
      setSubmissionDetail(detail);
      await loadReviewTimeline(detail.id, false, isCurrent);
      if (!isCurrent()) return;
      setWithdrawOpen(false);
    } catch (error) {
      setDetailError(getErrorMessage(error, '撤回申请失败'));
      reportError(error, {
        title: '撤回插件申请失败',
        context: {
          module: 'myPlugins',
          action: 'withdrawSubmission',
          submissionId: submissionDetail.id,
        },
      });
    } finally {
      setWithdrawing(false);
    }
  };

  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
        <h1 className="mb-6 text-3xl font-bold text-white">我的插件申请</h1>

        <div className="mb-5 flex border-b border-slate-800">
          {[
            ['submissions', '审核申请', stats.total],
            ['published', '已发布插件', publishedSubmissions.length]
          ].map(([view, label, count]) => (
            <button
              key={view}
              type="button"
              onClick={() => setActiveView(view as 'submissions' | 'published')}
              className={`border-b-2 px-1 pb-3 pr-6 text-sm transition-colors ${
                activeView === view
                  ? 'border-primary text-primary'
                  : 'border-transparent text-slate-500 hover:text-slate-300'
              }`}
            >
              {label}
              <span className="ml-2 text-xs text-slate-500">{count}</span>
            </button>
          ))}
        </div>

        {isLoading ? (
          <motion.div variants={softReveal} initial="initial" animate="animate" className="py-20 text-center">
            <p className="text-lg text-slate-400">正在加载我的插件...</p>
          </motion.div>
        ) : errorMessage ? (
          <motion.div variants={softReveal} initial="initial" animate="animate" className="rounded-xl border border-red-500/20 bg-red-500/10 p-6 text-red-300">
            {errorMessage}
          </motion.div>
        ) : submissions.length === 0 ? (
          <motion.div variants={softReveal} initial="initial" animate="animate" className="rounded-2xl border border-slate-800/50 bg-[#1A1A2E] p-12 text-center">
            <Package className="mx-auto mb-4 h-12 w-12 text-slate-500" />
            <h2 className="text-xl font-semibold text-white">还没有提交插件申请</h2>
            <p className="mt-2 text-slate-400">提交你的第一个插件申请后，它会出现在这里。</p>
            <Link to="/upload" className="mt-6 inline-flex">
              <Button className="bg-primary hover:bg-primary/90 text-primary-foreground">
                <Plus className="mr-2 h-4 w-4" />
                去提交申请
              </Button>
            </Link>
          </motion.div>
        ) : visibleSubmissions.length === 0 ? (
          <motion.div variants={softReveal} initial="initial" animate="animate" className="rounded-2xl border border-slate-800/50 bg-[#1A1A2E] p-12 text-center">
            <Package className="mx-auto mb-4 h-12 w-12 text-slate-500" />
            <h2 className="text-xl font-semibold text-white">还没有已发布插件</h2>
            <p className="mt-2 text-slate-400">审核通过并发布后，对应插件会出现在这里。</p>
          </motion.div>
        ) : (
          <motion.div variants={listContainer} initial="initial" animate="animate" className="divide-y divide-slate-800/70 overflow-hidden rounded-xl border border-slate-800/70 bg-[#171728]">
            {visibleSubmissions.map((submission) => {
              const snapshot = submission.current_snapshot;
              const meta = statusMeta[submissionStatusKey(submission)] ?? statusMeta.submitted;
              const progress = submission.review_progress
                ? presentSubmissionReviewProgress(submission.review_progress)
                : null;
              const StatusIcon = meta.icon;
              const closedAt = submission.closed_at;
              const isHighlighted = submission.id === highlightedSubmissionId;

              return (
                <article
                  key={submission.id}
                  className={`p-4 opacity-100 transition-colors ${
                    isHighlighted
                      ? 'bg-primary/10'
                      : 'hover:bg-slate-900/40'
                  }`}
                >
                  <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                    <div className="min-w-0">
                      <div className="mb-1.5 flex flex-wrap items-center gap-2">
                        <Badge variant="outline" className={meta.className}>
                          <StatusIcon className="mr-1 h-3 w-3" />
                          {meta.label}
                        </Badge>
                        {isHighlighted && (
                          <Badge variant="outline" className="border-primary/30 bg-primary/10 text-primary">
                            刚刚提交
                          </Badge>
                        )}
                        <span className="text-xs font-mono text-slate-500">申请 #{submission.id}</span>
                      </div>
                      <h2 className="truncate text-base font-semibold text-white">{snapshot?.plugin_name ?? `提交 #${submission.id}`}</h2>
                      <p className="mt-1 line-clamp-1 max-w-3xl text-sm text-slate-400">
                        {snapshot?.description || snapshot?.short_description || '暂无简介'}
                      </p>
                      {progress && submission.status !== 'closed' && (
                        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
                          <span className="font-medium text-slate-200">{progress.title}</span>
                          <span className="rounded-full border border-primary/20 bg-primary/5 px-2 py-0.5 text-xs text-primary">
                            {progress.actorLabel}
                          </span>
                        </div>
                      )}
                      <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-slate-500">
                        <span className="inline-flex items-center gap-1">
                          <Calendar className="h-4 w-4" />
                          提交于 {formatDate(submission.submitted_at ?? submission.created_at)}
                        </span>
                        {snapshot?.repo_url && (
                          <a
                            href={snapshot.repo_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-slate-400 hover:text-white"
                          >
                            <Github className="h-4 w-4" />
                            GitHub
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {(snapshot?.tags ?? []).map((tag) => (
                          <span key={tag} className="rounded-md border border-slate-800 bg-slate-950/60 px-2 py-1 text-xs text-slate-400">
                            {tag}
                          </span>
                        ))}
                      </div>
                      {closedAt && (
                        <div className="mt-4 rounded-xl border border-slate-800/70 bg-slate-950/40 p-4">
                          <div className="mb-1 text-sm font-medium text-slate-300">
                            审核状态
                          </div>
                          <div className="text-xs text-slate-500">
                            关闭时间 {formatDate(closedAt)}
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="flex shrink-0 items-center gap-2 md:self-center">
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() => openSubmissionDetail(submission.id)}
                        className="h-9 border-slate-700 bg-transparent text-slate-200 hover:border-primary/60 hover:bg-primary/10 hover:text-primary"
                      >
                        <Eye className="mr-2 h-4 w-4 text-primary" />
                        查看详情
                      </Button>
                      {submission.plugin_id && submission.decision === 'approved' && (
                        <>
                          <Link to={`/plugin/${submission.plugin_id}?tab=versions&action=publish`}>
                            <Button className="bg-primary text-primary-foreground hover:bg-primary/90">
                              <Plus className="mr-1.5 h-3.5 w-3.5" />
                              发布新版本
                            </Button>
                          </Link>
                          <Link to={`/plugin/${submission.plugin_id}`}>
                            <Button variant="outline" className="border-slate-700 text-slate-300 hover:bg-slate-800 hover:text-white">
                              查看插件页
                            </Button>
                          </Link>
                        </>
                      )}
                    </div>
                  </div>
                </article>
              );
            })}
          </motion.div>
        )}
      </div>

      <Dialog
        open={selectedDetailId !== null}
        onOpenChange={(open) => {
          if (!open) {
            detailRequestGeneration.current += 1;
            setReviewRefreshing(false);
            setSelectedDetailId(null);
            setSubmissionDetail(null);
            setAutomatedChecks([]);
            setAutomatedFindings([]);
            setFindingDiff(null);
            setReviewTimeline([]);
            setTimelineLoading(false);
            setTimelineError(false);
            setDetailError('');
          }
        }}
      >
        <DialogContent className="max-h-[88vh] overflow-y-auto border-slate-800 bg-[#11111d] text-slate-100 sm:max-w-4xl">
          <DialogHeader>
            <DialogTitle className="pr-8 text-2xl">
              {detailSnapshot?.plugin_name ?? selectedSubmission?.current_snapshot?.plugin_name ?? '申请详情'}
            </DialogTitle>
            <DialogDescription>
              申请 #{selectedDetailId} 的提交快照、审核意见和处理记录。
            </DialogDescription>
          </DialogHeader>

          {detailLoading ? (
            <div className="space-y-3 py-8">
              <div className="h-6 w-48 animate-pulse rounded bg-slate-800" />
              <div className="h-28 animate-pulse rounded-xl bg-slate-800/70" />
              <div className="h-36 animate-pulse rounded-xl bg-slate-800/70" />
            </div>
          ) : detailError ? (
            <div className="rounded-xl border border-red-500/20 bg-red-500/10 p-4 text-red-300">
              {detailError}
            </div>
          ) : (
            <div className="space-y-5">
              <section className="rounded-xl border border-primary/20 bg-primary/10 p-4">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div>
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                      <Badge variant="outline" className={detailStatusMeta.className}>
                        {detailStatusMeta.label}
                      </Badge>
                      <Badge variant="outline" className="border-primary/30 bg-primary/10 text-primary">
                        Revision {currentRevision}
                      </Badge>
                    </div>
                    <h3 className="text-base font-semibold text-white">
                      {progressPresentation?.title ?? statusGuide.title}
                    </h3>
                    <p className="mt-1 text-sm leading-6 text-slate-300">
                      {progressPresentation?.description ?? statusGuide.description}
                    </p>
                    {progressPresentation && (
                      <>
                        <div className="mt-3 inline-flex rounded-full border border-primary/25 bg-slate-950/40 px-3 py-1 text-xs font-medium text-primary">
                          下一步：{progressPresentation.actorLabel}
                        </div>
                        <p className="mt-3 text-sm leading-6 text-slate-300">
                          {progressPresentation.guidance}
                        </p>
                        {progressPresentation.action === 'submit_revision' && (
                          <Button
                            type="button"
                            onClick={() => setRevisionOpen(true)}
                            className="mt-3 bg-primary text-primary-foreground hover:bg-primary/90"
                          >
                            提交修复后的 commit
                          </Button>
                        )}
                      </>
                    )}
                  </div>
                  {pendingComments.length > 0 && (
                    <div className="rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-2 text-sm text-slate-300">
                      待处理 {pendingComments.length}
                    </div>
                  )}
                </div>
              </section>

              {detailSnapshot && (
                <section className="rounded-xl border border-slate-800 bg-slate-950/40 p-4">
                  <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h3 className="font-semibold text-white">插件仓库验证（可选增强）</h3>
                      <p className="mt-1 text-sm text-slate-400">
                        Market 读取当前 commit {detailSnapshot.resolved_commit?.slice(0, 12) || '尚未锁定'}
                        {' '}的 GitHub Actions 证据；不会拉取仓库、触发插件 Workflow 或代为运行 Ruff。
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline">{automatedChecks.length} 项检查</Badge>
                      {submissionDetail && (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={reviewRefreshing}
                          onClick={() => void refreshSelectedReview(submissionDetail.id)}
                        >
                          <RefreshCw className={`mr-2 h-4 w-4 ${reviewRefreshing ? 'animate-spin' : ''}`} />
                          刷新页面状态
                        </Button>
                      )}
                    </div>
                  </div>
                  {automatedChecks.length === 0 ? (
                    <div className="rounded-lg border border-dashed border-slate-800 p-4 text-sm text-slate-400">
                      <p>当前快照尚无验证状态。可以让 Market 读取仓库状态；若未接入标准 Verify CI，本申请会明确降级为人工审核。</p>
                      {submissionDetail && ['submitted', 'in_review'].includes(submissionDetail.status) && (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          className="mt-3"
                          disabled={verificationRequestingCheck !== null}
                          onClick={() => void requestVerificationRead(
                            submissionDetail.id,
                            detailSnapshot.id,
                            'plugin.verify'
                          )}
                        >
                          <RefreshCw className={`mr-2 h-3.5 w-3.5 ${
                            verificationRequestingCheck ? 'animate-spin' : ''
                          }`} />
                          读取 GitHub 验证状态
                        </Button>
                      )}
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {automatedChecks.map((check) => {
                        const presentation = presentVerificationCheck(check);
                        const verificationDegraded = isDegradedPluginVerification(check);
                        const optionalVerification = check.check_id === 'plugin.verify';
                        const lastCheckedAt = formatDateTime(
                          check.last_checked_at ?? check.completed_at
                        );
                        const repositoryActionsUrl = githubActionsUrl(detailSnapshot.repo_url);
                        const canRetry = Boolean(
                          submissionDetail
                          && detailSnapshot
                          && ['submitted', 'in_review'].includes(submissionDetail.status)
                          && check.execution_state === 'idle'
                        );
                        return (
                          <div
                            key={check.check_id}
                            className={`rounded-lg border p-3 ${automatedCheckToneClass(presentation.tone)}`}
                          >
                            <div className="flex flex-wrap items-start justify-between gap-3">
                              <div>
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="font-medium text-white">{presentation.label}</span>
                                  {verificationDegraded ? (
                                    <Badge variant="outline">已降级人工审核</Badge>
                                  ) : optionalVerification ? (
                                    <Badge variant="outline">可选增强</Badge>
                                  ) : (
                                    <>
                                      {check.required && <Badge variant="outline">必需</Badge>}
                                      {check.blocking && <Badge variant="outline">阻断</Badge>}
                                    </>
                                  )}
                                </div>
                                <p className="mt-2 text-sm leading-6 text-slate-300">
                                  {presentation.summary}
                                </p>
                                <p className="mt-2 text-xs font-medium text-slate-200">
                                  {presentation.nextActorLabel}
                                </p>
                                <p className="mt-1 text-xs leading-5 text-slate-400">
                                  {presentation.guidance}
                                </p>
                                {check.details_url && (
                                  <a
                                    href={check.details_url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="mt-2 inline-flex items-center gap-1 text-xs text-blue-300 hover:text-blue-200"
                                  >
                                    查看插件仓库 Actions 运行
                                    <ExternalLink className="h-3 w-3" />
                                  </a>
                                )}
                                {!check.details_url && repositoryActionsUrl && (
                                  <a
                                    href={repositoryActionsUrl}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="mt-2 inline-flex items-center gap-1 text-xs text-blue-300 hover:text-blue-200"
                                  >
                                    打开插件仓库 Actions
                                    <ExternalLink className="h-3 w-3" />
                                  </a>
                                )}
                              </div>
                              <div className="flex flex-wrap gap-2 text-xs">
                                <Badge variant="outline">{presentation.executionLabel}</Badge>
                                <Badge variant="outline">{presentation.conclusionLabel}</Badge>
                                {check.finding_count > 0 && (
                                  <Badge variant="outline">{check.finding_count} 项发现</Badge>
                                )}
                              </div>
                            </div>
                            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                              {lastCheckedAt ? (
                                <p className="text-xs text-slate-500">上次读取于 {lastCheckedAt}</p>
                              ) : <span />}
                              {submissionDetail && detailSnapshot && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  disabled={!canRetry || verificationRequestingCheck !== null}
                                  title={canRetry
                                    ? '让 Market 重新读取当前 commit 的 GitHub Actions 验证证据'
                                    : '仅当前审核中的空闲验证可以重新读取'}
                                  onClick={() => void requestVerificationRead(
                                    submissionDetail.id,
                                    detailSnapshot.id,
                                    check.check_id
                                  )}
                                >
                                  <RefreshCw className={`mr-2 h-3.5 w-3.5 ${
                                    verificationRequestingCheck === check.check_id ? 'animate-spin' : ''
                                  }`} />
                                  {presentation.refreshLabel}
                                </Button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              )}

              {(findingDiffError || (findingDiff && findingDiff.checks.length > 0)) && (
                <ReviewFindingDiffPanel diff={findingDiff} isError={findingDiffError} />
              )}

              {automatedFindings.length > 0 && (
                <section className="rounded-xl border border-amber-500/20 bg-amber-500/5 p-4">
                  <div className="mb-3 flex items-center justify-between gap-3">
                    <h3 className="flex items-center gap-2 font-semibold text-white">
                      <TriangleAlert className="h-4 w-4 text-amber-300" />
                      验证发现
                    </h3>
                    <span className="text-xs text-amber-200">{automatedFindings.length} 项</span>
                  </div>
                  <div className="space-y-3">
                    {presentSubmissionReviewProgress({
                      ...(submissionDetail?.review_progress ?? {
                        phase: 'author_action',
                        next_actor: 'author',
                        title: '',
                        description: '',
                      }),
                      findings: automatedFindings,
                    }).findings.map((finding) => (
                      <div key={finding.id} className="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
                        <div className="mb-2 flex flex-wrap gap-2 text-xs">
                          <Badge variant="outline" className={severityClass(finding.severity)}>
                            {finding.rule}
                          </Badge>
                          <span className="font-mono text-slate-400">{finding.location}</span>
                        </div>
                        <p className="whitespace-pre-wrap text-sm leading-6 text-slate-300">
                          {finding.message}
                        </p>
                      </div>
                    ))}
                  </div>
                  <p className="mt-3 text-sm text-slate-400">
                    修复后 push 新 commit，并在当前申请中提交更新；无需重新创建申请。
                  </p>
                </section>
              )}

              <section className="rounded-xl border border-slate-800 bg-slate-950/40 p-4">
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className={detailStatusMeta.className}>
                    {detailStatusMeta.label}
                  </Badge>
                  <span className="text-xs text-slate-500">
                    创建于 {formatDate(submissionDetail?.created_at ?? selectedSubmission?.created_at)}
                  </span>
                  <span className="text-xs text-slate-500">
                    提交于 {formatDate(submissionDetail?.submitted_at ?? selectedSubmission?.submitted_at)}
                  </span>
                </div>
                <p className="text-sm leading-6 text-slate-300">
                  {detailSnapshot?.description || detailSnapshot?.short_description || '暂无简介'}
                </p>
                <div className="mt-4 grid gap-3 text-sm md:grid-cols-2">
                  <div>
                    <div className="text-slate-500">插件 slug</div>
                    <div className="mt-1 font-mono text-slate-300">{detailSnapshot?.plugin_slug ?? '-'}</div>
                  </div>
                  <div>
                    <div className="text-slate-500">分区</div>
                    <div className="mt-1 text-slate-300">{detailSnapshot?.zone_slug ?? '-'}</div>
                  </div>
                  <div>
                    <div className="text-slate-500">分支或标签</div>
                    <div className="mt-1 font-mono text-slate-300">{detailSnapshot?.submitted_ref ?? '-'}</div>
                  </div>
                  <div>
                    <div className="text-slate-500">Commit</div>
                    <div className="mt-1 truncate font-mono text-slate-300">{detailSnapshot?.resolved_commit ?? '-'}</div>
                  </div>
                  <div className="md:col-span-2">
                    <div className="text-slate-500">仓库</div>
                    {detailSnapshot?.repo_url ? (
                      <a
                        href={detailSnapshot.repo_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="mt-1 inline-flex items-center gap-1 break-all text-primary hover:text-primary/80"
                      >
                        <Github className="h-4 w-4 shrink-0" />
                        {detailSnapshot.repo_url}
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    ) : (
                      <div className="mt-1 text-slate-300">-</div>
                    )}
                  </div>
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  {(detailSnapshot?.tags ?? []).map((tag) => (
                    <span key={tag} className="rounded-md border border-slate-800 bg-slate-950 px-2 py-1 text-xs text-slate-400">
                      {tag}
                    </span>
                  ))}
                </div>
              </section>

              {canSubmitRevision && (
                <section className="rounded-xl border border-slate-800 bg-slate-950/40 p-4">
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <div>
                      <h3 className="font-semibold text-white">提交更新</h3>
                      <p className="mt-1 text-sm text-slate-500">
                        修复审核意见后提交新的快照，申请会回到待审核。
                      </p>
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => setRevisionOpen((open) => !open)}
                      className="border-slate-700 text-slate-300 hover:bg-slate-800 hover:text-white"
                    >
                      {revisionOpen ? '收起' : '提交更新'}
                    </Button>
                  </div>

                  {revisionOpen && (
                    <div className="mt-4 grid gap-4">
                      <div className="grid gap-4 md:grid-cols-2">
                        <div className="space-y-2 md:col-span-2">
                          <Label htmlFor="revision-note" className="text-slate-300">更新说明</Label>
                          <Textarea
                            id="revision-note"
                            value={revisionForm.note}
                            onChange={(event) => updateRevisionField('note', event.target.value)}
                            placeholder="说明你处理了哪些审核意见"
                            className="min-h-20 border-slate-700 bg-[#0F0F1A] text-slate-200"
                          />
                        </div>
                        <div className="space-y-2">
                          <Label htmlFor="revision-ref" className="text-slate-300">分支或标签</Label>
                          <Input
                            id="revision-ref"
                            value={revisionForm.submitted_ref}
                            onChange={(event) => updateRevisionField('submitted_ref', event.target.value)}
                            placeholder="main / v0.2.1"
                            className="border-slate-700 bg-[#0F0F1A] text-slate-200"
                          />
                        </div>
                        <div className="space-y-2">
                          <Label htmlFor="revision-commit" className="text-slate-300">Commit</Label>
                          <Input
                            id="revision-commit"
                            value={revisionForm.resolved_commit}
                            onChange={(event) => updateRevisionField('resolved_commit', event.target.value)}
                            placeholder="40 位 commit hash"
                            className="border-slate-700 bg-[#0F0F1A] text-slate-200"
                          />
                        </div>
                      </div>

                      <button
                        type="button"
                        onClick={() => setRevisionMoreOpen((open) => !open)}
                        className="inline-flex w-fit items-center gap-1 text-sm text-slate-400 hover:text-white"
                      >
                        更多证明材料
                        <ChevronDown className={`h-4 w-4 transition-transform ${revisionMoreOpen ? 'rotate-180' : ''}`} />
                      </button>

                      {revisionMoreOpen && (
                        <div className="grid gap-4 md:grid-cols-2">
                          <div className="space-y-2 md:col-span-2">
                            <Label htmlFor="revision-description" className="text-slate-300">简介</Label>
                            <Textarea
                              id="revision-description"
                              value={revisionForm.description}
                              onChange={(event) => updateRevisionField('description', event.target.value)}
                              className="min-h-24 border-slate-700 bg-[#0F0F1A] text-slate-200"
                            />
                          </div>
                        <div className="space-y-2">
                          <Label htmlFor="revision-license" className="text-slate-300">开源协议</Label>
                          <Input
                            id="revision-license"
                            value={revisionForm.license_name}
                            onChange={(event) => updateRevisionField('license_name', event.target.value)}
                            placeholder="MIT / Apache-2.0"
                            className="border-slate-700 bg-[#0F0F1A] text-slate-200"
                          />
                        </div>
                        </div>
                      )}
                      <div className="flex justify-end">
                        <Button
                          type="button"
                          onClick={submitRevision}
                          disabled={revisionSubmitting}
                          className="bg-primary text-primary-foreground hover:bg-primary/90"
                        >
                          {revisionSubmitting ? '提交中...' : '提交更新快照'}
                        </Button>
                      </div>
                    </div>
                  )}
                </section>
              )}

              <section className="rounded-xl border border-slate-800 bg-slate-950/40 p-4">
                <div className="mb-3 flex items-center justify-between gap-3">
                  <h3 className="flex items-center gap-2 font-semibold text-white">
                    <MessageSquare className="h-4 w-4 text-primary" />
                    审核意见
                  </h3>
                  {submissionDetail?.review_counts && (
                    <div className="text-xs text-slate-500">
                      未解决 {submissionDetail.review_counts.unresolved}
                    </div>
                  )}
                </div>
                {detailComments.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-slate-800 p-5 text-center text-sm text-slate-500">
                    暂无审核意见
                  </div>
                ) : (
                  <div className="space-y-5">
                    {pendingComments.length > 0 && (
                      <div>
                        <h4 className="mb-2 text-sm font-medium text-slate-300">待处理</h4>
                        <div className="space-y-3">
                          {pendingComments.map((comment) => (
                            <div key={comment.id} className="rounded-lg border border-slate-800 bg-[#151527] p-3">
                              <div className="mb-2 flex flex-wrap items-center gap-2">
                                <Badge variant="outline" className={severityClass(comment.severity)}>
                                  {severityMeta[comment.severity].label}
                                </Badge>
                                <span className="text-xs text-slate-500">{targetAreaLabels[comment.target_area]}</span>
                                {comment.target_ref && <span className="text-xs text-slate-500">{comment.target_ref}</span>}
                              </div>
                              <p className="whitespace-pre-wrap text-sm leading-6 text-slate-300">{comment.body}</p>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {resolvedComments.length > 0 && (
                      <div>
                        <h4 className="mb-2 text-sm font-medium text-slate-400">已处理</h4>
                        <div className="space-y-3">
                          {resolvedComments.map((comment) => (
                            <div key={comment.id} className="rounded-lg border border-slate-800 bg-[#151527]/70 p-3">
                              <div className="mb-2 flex flex-wrap items-center gap-2">
                                <Badge variant="outline" className={severityClass(comment.severity)}>
                                  {severityMeta[comment.severity].label}
                                </Badge>
                                <span className="text-xs text-slate-500">{targetAreaLabels[comment.target_area]}</span>
                                {comment.target_ref && <span className="text-xs text-slate-500">{comment.target_ref}</span>}
                                <Badge variant="outline" className="border-green-500/30 bg-green-500/10 text-green-300">
                                  已解决
                                </Badge>
                              </div>
                              <p className="whitespace-pre-wrap text-sm leading-6 text-slate-400">{comment.body}</p>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </section>

              <ReviewTimeline
                items={reviewTimeline}
                isLoading={timelineLoading}
                isError={timelineError}
              />

              {submissionDetail?.plugin_id && submissionDetail.decision === 'approved' && (
                <div className="flex justify-end">
                  <Link to={`/plugin/${submissionDetail.plugin_id}`}>
                    <Button className="bg-primary text-primary-foreground hover:bg-primary/90">
                      查看已发布插件
                    </Button>
                  </Link>
                </div>
              )}
              {canWithdraw && (
                <div className="flex justify-end border-t border-slate-800 pt-4">
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => setWithdrawOpen(true)}
                    className="border-red-500/30 text-red-300 hover:bg-red-500/10 hover:text-red-200"
                  >
                    <Trash2 className="mr-2 h-4 w-4" />
                    撤回申请
                  </Button>
                </div>
              )}
            </div>
          )}
        </DialogContent>
      </Dialog>

      <AlertDialog open={withdrawOpen} onOpenChange={setWithdrawOpen}>
        <AlertDialogContent className="border-slate-800 bg-[#11111d] text-slate-100">
          <AlertDialogHeader>
            <AlertDialogTitle>确认撤回这条申请？</AlertDialogTitle>
            <AlertDialogDescription className="text-slate-400">
              撤回后申请会关闭，已有快照、GitHub Actions 验证和审核记录仍会保留用于审计；如要继续投稿，需要重新创建申请。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={withdrawing}>继续保留</AlertDialogCancel>
            <AlertDialogAction
              disabled={withdrawing}
              onClick={(event) => {
                event.preventDefault();
                void withdrawSubmission();
              }}
              className="bg-red-600 text-white hover:bg-red-500"
            >
              {withdrawing ? '正在撤回...' : '确认撤回'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </main>
  );
}
