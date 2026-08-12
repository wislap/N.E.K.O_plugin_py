import { copy, currentLocale } from "../i18n/index.js";
import { formatDate as formatLocalizedDate } from "../i18n/format.js";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import {
  Calendar,
  CheckCircle,
  Clock,
  Eye,
  ExternalLink,
  Github,
  Package,
  Plus,
  ShieldOff,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SubmissionDetailWorkspace } from "@/components/submissions/SubmissionDetailWorkspace";
import { submissionsApi, type PluginSubmission } from "@/services/submissions";
import { isMarketSessionChangeStorageKey } from "@/services/auth-session";
import { authRoute, currentMarketPath } from "@/services/oauth";
import { listContainer, softReveal } from "@/lib/animations";
import { isDebugAuthEnabled } from "@/lib/debug";
import { getErrorMessage, reportError } from "@/lib/error-reporting";
import { presentSubmissionReviewProgress } from "@/lib/submission-review-presentation";

function statusMeta(): Record<
  string,
  { label: string; className: string; icon: typeof Clock }
> {
  return {
  draft: {
    label: copy("submission:auto.submissionDetailWorkspace.draft"),
    className: "border-slate-500/20 bg-slate-500/10 text-slate-300",
    icon: Clock,
  },
  submitted: {
    label: copy("submission:auto.submissionDetailWorkspace.submitted"),
    className: "border-yellow-500/20 bg-yellow-500/10 text-yellow-300",
    icon: Clock,
  },
  in_review: {
    label: copy("submission:auto.submissionDetailWorkspace.inReviewProcess"),
    className: "border-blue-500/20 bg-blue-500/10 text-blue-300",
    icon: Clock,
  },
  closed_approved: {
    label: copy("submission:auto.submissionDetailWorkspace.passed"),
    className: "border-green-500/20 bg-green-500/10 text-green-300",
    icon: CheckCircle,
  },
  closed_rejected: {
    label: copy("submission:auto.myPlugins.rejected"),
    className: "border-red-500/20 bg-red-500/10 text-red-300",
    icon: XCircle,
  },
  closed: {
    label: copy("submission:auto.submissionDetailWorkspace.closed"),
    className: "border-slate-500/20 bg-slate-500/10 text-slate-300",
    icon: ShieldOff,
  },
  };
}

function formatDate(value?: string | null) {
  if (!value) {
    return "-";
  }
  return formatLocalizedDate(value, currentLocale());
}

function submissionStatusKey(submission: PluginSubmission) {
  if (submission.status !== "closed") {
    return submission.status;
  }
  if (submission.decision === "approved") return "closed_approved";
  if (submission.decision === "rejected") return "closed_rejected";
  return "closed";
}

export function MyPlugins() {
  const location = useLocation();
  const navigate = useNavigate();
  const searchParams = useMemo(
    () => new URLSearchParams(location.search),
    [location.search],
  );
  const highlightedSubmissionId = Number(searchParams.get("submission") ?? 0);
  const [submissions, setSubmissions] = useState<PluginSubmission[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState("");
  const [activeView, setActiveView] = useState<"submissions" | "published">(
    "submissions",
  );
  const [selectedDetailId, setSelectedDetailId] = useState<number | null>(null);
  const autoOpenedSubmissionId = useRef<number | null>(null);
  const detailOpenerRef = useRef<HTMLButtonElement | null>(null);

  const loadSubmissions = useCallback(async (showLoading = false) => {
    try {
      if (showLoading) setIsLoading(true);
      setErrorMessage("");
      const data = await submissionsApi.mine();
      setSubmissions(data.items);
    } catch (loadError) {
      setErrorMessage(getErrorMessage(loadError, copy("submission:auto.myPlugins.myPluginFailedToLoad")));
      reportError(loadError, {
        title: copy("submission:auto.myPlugins.myPluginFailedToLoad"),
        context: { module: "myPlugins", action: "submissionsMine" },
      });
    } finally {
      if (showLoading) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    const protectedPath = currentMarketPath(location);
    const redirectToLoginIfSignedOut = () => {
      if (localStorage.getItem("token") || isDebugAuthEnabled) return;
      if (currentMarketPath() !== protectedPath) return;
      navigate(authRoute("login", protectedPath), {
        replace: true,
      });
    };
    const syncStoredSession = (event: StorageEvent) => {
      if (isMarketSessionChangeStorageKey(event.key)) {
        redirectToLoginIfSignedOut();
      }
    };

    redirectToLoginIfSignedOut();
    window.addEventListener("auth:changed", redirectToLoginIfSignedOut);
    window.addEventListener("storage", syncStoredSession);
    return () => {
      window.removeEventListener("auth:changed", redirectToLoginIfSignedOut);
      window.removeEventListener("storage", syncStoredSession);
    };
  }, [location, navigate]);

  useEffect(() => {
    if (!localStorage.getItem("token") && !isDebugAuthEnabled) return;

    const timer = window.setTimeout(() => void loadSubmissions(true), 0);
    return () => window.clearTimeout(timer);
  }, [loadSubmissions, location]);

  const stats = useMemo(
    () => ({
      total: submissions.length,
      pending: submissions.filter(
        (submission) =>
          submission.status === "submitted" ||
          submission.status === "in_review",
      ).length,
      approved: submissions.filter(
        (submission) => submission.decision === "approved",
      ).length,
      rejected: submissions.filter(
        (submission) => submission.decision === "rejected",
      ).length,
    }),
    [submissions],
  );

  const publishedSubmissions = useMemo(
    () =>
      submissions.filter(
        (submission) =>
          submission.plugin_id && submission.decision === "approved",
      ),
    [submissions],
  );
  const visibleSubmissions =
    activeView === "published" ? publishedSubmissions : submissions;

  const openSubmissionDetail = useCallback((
    submissionId: number,
    opener: HTMLButtonElement | null = null,
  ) => {
    detailOpenerRef.current = opener;
    setSelectedDetailId(submissionId);
  }, []);

  const closeSubmissionDetail = useCallback(() => {
    const opener = detailOpenerRef.current;
    detailOpenerRef.current = null;
    setSelectedDetailId(null);
    window.requestAnimationFrame(() => {
      if (opener?.isConnected) opener.focus();
    });
  }, []);

  useEffect(() => {
    if (
      isLoading ||
      !highlightedSubmissionId ||
      autoOpenedSubmissionId.current === highlightedSubmissionId ||
      !submissions.some(
        (submission) => submission.id === highlightedSubmissionId,
      )
    ) {
      return;
    }
    autoOpenedSubmissionId.current = highlightedSubmissionId;
    openSubmissionDetail(highlightedSubmissionId);
  }, [highlightedSubmissionId, isLoading, openSubmissionDetail, submissions]);

  const selectedSubmission =
    submissions.find((submission) => submission.id === selectedDetailId) ??
    null;
  const localizedStatusMeta = statusMeta();
  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
        <h1 className="mb-6 text-3xl font-bold text-white">{copy("submission:auto.myPlugins.myPluginApplication")}</h1>

        <div className="mb-5 flex border-b border-slate-800">
          {[
            ["submissions", copy("submission:auto.myPlugins.reviewApplication"), stats.total],
            ["published", copy("submission:auto.myPlugins.publishedPlugin"), publishedSubmissions.length],
          ].map(([view, label, count]) => (
            <button
              key={view}
              type="button"
              onClick={() => setActiveView(view as "submissions" | "published")}
              className={`border-b-2 px-1 pb-3 pr-6 text-sm transition-colors ${
                activeView === view
                  ? "border-primary text-primary"
                  : "border-transparent text-slate-500 hover:text-slate-300"
              }`}
            >
              {label}
              <span className="ml-2 text-xs text-slate-500">{count}</span>
            </button>
          ))}
        </div>

        {isLoading ? (
          <motion.div
            variants={softReveal}
            initial="initial"
            animate="animate"
            className="py-20 text-center"
          >
            <p className="text-lg text-slate-400">{copy("submission:auto.myPlugins.loadingMyPlugin")}</p>
          </motion.div>
        ) : errorMessage ? (
          <motion.div
            variants={softReveal}
            initial="initial"
            animate="animate"
            className="rounded-xl border border-red-500/20 bg-red-500/10 p-6 text-red-300"
          >
            {errorMessage}
          </motion.div>
        ) : submissions.length === 0 ? (
          <motion.div
            variants={softReveal}
            initial="initial"
            animate="animate"
            className="rounded-2xl border border-slate-800/50 bg-[#1A1A2E] p-12 text-center"
          >
            <Package className="mx-auto mb-4 h-12 w-12 text-slate-500" />
            <h2 className="text-xl font-semibold text-white">
              {copy("submission:auto.myPlugins.noPlugInApplicationHasBeenSubmittedYet")}
            </h2>
            <p className="mt-2 text-slate-400">
              {copy("submission:auto.myPlugins.afterYouSubmitYourFirstPluginRequestIt")}
            </p>
            <Button
              asChild
              className="bg-primary hover:bg-primary/90 text-primary-foreground mt-6"
            >
              <Link to="/upload">
                <Plus className="mr-2 h-4 w-4" />
                {copy("submission:auto.myPlugins.goToSubmitApplication")}
              </Link>
            </Button>
          </motion.div>
        ) : visibleSubmissions.length === 0 ? (
          <motion.div
            variants={softReveal}
            initial="initial"
            animate="animate"
            className="rounded-2xl border border-slate-800/50 bg-[#1A1A2E] p-12 text-center"
          >
            <Package className="mx-auto mb-4 h-12 w-12 text-slate-500" />
            <h2 className="text-xl font-semibold text-white">
              {copy("submission:auto.myPlugins.noPluginsHaveBeenPublishedYet")}
            </h2>
            <p className="mt-2 text-slate-400">
              {copy("submission:auto.myPlugins.afterItIsApprovedAndPublishedTheCorresponding")}
            </p>
          </motion.div>
        ) : (
          <motion.div
            variants={listContainer}
            initial="initial"
            animate="animate"
            className="divide-y divide-slate-800/70 overflow-hidden rounded-xl border border-slate-800/70 bg-[#171728]"
          >
            {visibleSubmissions.map((submission) => {
              const snapshot = submission.current_snapshot;
              const meta =
                localizedStatusMeta[submissionStatusKey(submission)] ??
                localizedStatusMeta.submitted;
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
                    isHighlighted ? "bg-primary/10" : "hover:bg-slate-900/40"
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
                          <Badge
                            variant="outline"
                            className="border-primary/30 bg-primary/10 text-primary"
                          >
                            {copy("submission:auto.myPlugins.justSubmitted")}
                          </Badge>
                        )}
                        <span className="text-xs font-mono text-slate-500">
                          {copy("submission:auto.submissionDetailWorkspace.apply")}{submission.id}
                        </span>
                      </div>
                      <h2 className="truncate text-base font-semibold text-white [overflow-wrap:anywhere]">
                        {snapshot?.plugin_name ?? copy("submission:auto.myPlugins.submitValue", { value1: submission.id })}
                      </h2>
                      <p className="mt-1 line-clamp-1 max-w-3xl text-sm text-slate-400">
                        {snapshot?.description ||
                          snapshot?.short_description ||
                          copy("submission:auto.myPlugins.noProfileYet")}
                      </p>
                      {progress && submission.status !== "closed" && (
                        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
                          <span className="font-medium text-slate-200">
                            {progress.title}
                          </span>
                          <span className="rounded-full border border-primary/20 bg-primary/5 px-2 py-0.5 text-xs text-primary">
                            {progress.actorLabel}
                          </span>
                        </div>
                      )}
                      <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-slate-500">
                        <span className="inline-flex items-center gap-1">
                          <Calendar className="h-4 w-4" />
                          {copy("submission:auto.myPlugins.submittedUnder")}{" "}
                          {formatDate(
                            submission.submitted_at ?? submission.created_at,
                          )}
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
                          <span
                            key={tag}
                            className="rounded-md border border-slate-800 bg-slate-950/60 px-2 py-1 text-xs text-slate-400"
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                      {closedAt && (
                        <div className="mt-4 rounded-xl border border-slate-800/70 bg-slate-950/40 p-4">
                          <div className="mb-1 text-sm font-medium text-slate-300">
                            {copy("submission:auto.myPlugins.reviewStatus")}
                          </div>
                          <div className="text-xs text-slate-500">
                            {copy("submission:auto.myPlugins.closingTime")} {formatDate(closedAt)}
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="flex min-w-0 flex-wrap items-center gap-2 md:shrink-0 md:self-center">
                      <Button
                        type="button"
                        variant="outline"
                        onClick={(event) =>
                          openSubmissionDetail(submission.id, event.currentTarget)
                        }
                        className="h-9 border-slate-700 bg-transparent text-slate-200 hover:border-primary/60 hover:bg-primary/10 hover:text-primary"
                      >
                        <Eye className="mr-2 h-4 w-4 text-primary" />
                        {copy("submission:auto.myPlugins.checkTheDetails")}
                      </Button>
                      {submission.plugin_id &&
                        submission.decision === "approved" && (
                          <>
                            <Button
                              asChild
                              className="bg-primary text-primary-foreground hover:bg-primary/90"
                            >
                              <Link
                                to={`/plugin/${submission.plugin_id}?tab=versions&action=publish`}
                              >
                                <Plus className="mr-1.5 h-3.5 w-3.5" />
                                {copy("submission:auto.publishFromReleaseDialog.releaseNewVersion")}
                              </Link>
                            </Button>
                            <Button
                              asChild
                              variant="outline"
                              className="border-slate-700 text-slate-300 hover:bg-slate-800 hover:text-white"
                            >
                              <Link to={`/plugin/${submission.plugin_id}`}>
                                {copy("submission:auto.myPlugins.viewThePluginPage")}
                              </Link>
                            </Button>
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

      <SubmissionDetailWorkspace
        key={selectedDetailId ?? "closed"}
        submissionId={selectedDetailId}
        fallbackSubmission={selectedSubmission}
        onOpenChange={(open) => {
          if (!open) closeSubmissionDetail();
        }}
        onSubmissionChanged={() => {
          void loadSubmissions(false);
        }}
      />
    </main>
  );
}
