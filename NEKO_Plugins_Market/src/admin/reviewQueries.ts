import { useCallback } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import {
  adminApi,
  type ReviewComment,
  type ReviewCommentPayload,
  type ReviewCommentUpdatePayload,
  type ReviewCounts,
  type ReviewSubmission,
  type ReviewSubmissionDetail
} from "@/services/adminApi";

export const reviewKeys = {
  overview: ["admin", "review", "overview"] as const,
  maintenance: ["admin", "review", "maintenance"] as const,
  operations: ["admin", "review", "operations"] as const,
  submissions: (params: Record<string, unknown>) => ["admin", "review", "submissions", params] as const,
  submission: (submissionId: number | null) => ["admin", "review", "submission", submissionId] as const,
  timeline: (submissionId: number | null) => ["admin", "review", "timeline", submissionId] as const,
  approvalGate: (submissionId: number | null) => ["admin", "review", "approval-gate", submissionId] as const,
  evidence: (submissionId: number | null, snapshotId: number | null) => [
    "admin", "review", "evidence", submissionId, snapshotId
  ] as const,
  findingDiff: (submissionId: number | null, snapshotId: number | null) => [
    "admin", "review", "finding-diff", submissionId, snapshotId
  ] as const,
  jobs: (submissionId: number | null, snapshotId: number | null) => [
    "admin", "review", "jobs", submissionId, snapshotId
  ] as const,
  checkMatrix: (submissionId: number | null, snapshotId: number | null) => [
    "admin", "review", "check-matrix", submissionId, snapshotId
  ] as const
};

export const REVIEW_WORKSPACE_LIST_PARAMS = {
  scope: "open",
  responsibility: "reviewer",
  page_size: 100,
} as const;
export const REVIEW_ARCHIVE_LIST_PARAMS = { scope: "archive", page_size: 100 } as const;

export function useReviewOverview() {
  return useQuery({
    queryKey: reviewKeys.overview,
    queryFn: adminApi.getReviewOverview,
    staleTime: 120 * 1000
  });
}

export function useReviewMaintenanceStats() {
  return useQuery({
    queryKey: reviewKeys.maintenance,
    queryFn: adminApi.getReviewMaintenanceStats,
    staleTime: 60 * 1000
  });
}

export function useReviewOperations() {
  return useQuery({
    queryKey: reviewKeys.operations,
    queryFn: adminApi.getReviewOperations,
    refetchInterval: 15000,
    staleTime: 10000
  });
}

export function useReviewSubmissions(params: Parameters<typeof adminApi.getReviewSubmissions>[0] = {}) {
  return useQuery({
    queryKey: reviewKeys.submissions(params),
    queryFn: () => adminApi.getReviewSubmissions(params),
    placeholderData: keepPreviousData,
    staleTime: 60 * 1000
  });
}

export function useReviewSubmission(submissionId: number | null) {
  return useQuery({
    queryKey: reviewKeys.submission(submissionId),
    queryFn: () => adminApi.getReviewSubmission(submissionId as number),
    enabled: submissionId !== null,
    staleTime: 60 * 1000
  });
}

export function useReviewTimeline(submissionId: number | null) {
  return useQuery({
    queryKey: reviewKeys.timeline(submissionId),
    queryFn: () => adminApi.getReviewTimeline(submissionId as number),
    enabled: submissionId !== null,
    staleTime: 1000
  });
}

export function useReviewApprovalGate(submissionId: number | null) {
  return useQuery({
    queryKey: reviewKeys.approvalGate(submissionId),
    queryFn: () => adminApi.getReviewApprovalGate(submissionId as number),
    enabled: submissionId !== null,
    refetchInterval: (query) => (
      query.state.data?.status === "waiting" ? 2000 : false
    ),
    staleTime: 1000
  });
}

export function useReviewEvidence(submissionId: number | null, snapshotId: number | null) {
  return useQuery({
    queryKey: reviewKeys.evidence(submissionId, snapshotId),
    queryFn: () => adminApi.getReviewEvidence(submissionId as number, snapshotId as number),
    enabled: submissionId !== null && snapshotId !== null,
    staleTime: 60 * 1000
  });
}

export function useReviewFindingDiff(submissionId: number | null, snapshotId: number | null) {
  return useQuery({
    queryKey: reviewKeys.findingDiff(submissionId, snapshotId),
    queryFn: () => adminApi.getReviewFindingDiff(submissionId as number, snapshotId as number),
    enabled: submissionId !== null && snapshotId !== null,
    staleTime: 1000
  });
}

export function useReviewJobs(submissionId: number | null, snapshotId: number | null) {
  return useQuery({
    queryKey: reviewKeys.jobs(submissionId, snapshotId),
    queryFn: () => adminApi.getReviewJobs(submissionId as number, snapshotId as number),
    enabled: submissionId !== null && snapshotId !== null,
    refetchInterval: (query) => (
      query.state.data?.some((job) => job.status === "queued" || job.status === "running")
        ? 2000
        : false
    ),
    staleTime: 1000
  });
}

export function useReviewCheckMatrix(submissionId: number | null, snapshotId: number | null) {
  return useQuery({
    queryKey: reviewKeys.checkMatrix(submissionId, snapshotId),
    queryFn: () => adminApi.getReviewCheckMatrix(submissionId as number, snapshotId as number),
    enabled: submissionId !== null && snapshotId !== null,
    refetchInterval: (query) => (
      query.state.data?.checks.some(
        (check) => check.execution_state === "queued" || check.execution_state === "running"
      )
        ? 2000
        : false
    ),
    staleTime: 1000
  });
}

/**
 * 意见线程发言成功后让审核员侧的投稿详情失效，使 finding 卡片的讨论计数
 * （`ReviewComment.thread.message_count`）跟着刷新。线程消息不接线到门禁与
 * 时间线，因此这里只失效投稿详情查询，不走 `invalidateReview` 的全量失效。
 */
export function useInvalidateReviewFindingThread(submissionId: number | null) {
  const queryClient = useQueryClient();

  return useCallback(async () => {
    if (submissionId === null) return;
    await queryClient.invalidateQueries({ queryKey: reviewKeys.submission(submissionId) });
  }, [queryClient, submissionId]);
}

export function usePrefetchReviewSubmission() {
  const queryClient = useQueryClient();

  return (submissionId: number) => queryClient.prefetchQuery({
    queryKey: reviewKeys.submission(submissionId),
    queryFn: () => adminApi.getReviewSubmission(submissionId),
    staleTime: 60 * 1000
  });
}

function countUnresolvedComments(comments: ReviewComment[]): ReviewCounts {
  return comments.reduce<ReviewCounts>((counts, comment) => {
    if (!comment.is_resolved) {
      counts.unresolved += 1;
      counts[comment.severity] += 1;
    }
    return counts;
  }, {
    critical: 0,
    major: 0,
    minor: 0,
    nitpick: 0,
    unresolved: 0
  });
}

function patchCachedComment(
  queryClient: QueryClient,
  submissionId: number,
  commentId: number,
  patchComment: (comment: ReviewComment) => ReviewComment
) {
  queryClient.setQueryData<ReviewSubmissionDetail>(reviewKeys.submission(submissionId), (current) => {
    if (!current) return current;

    let currentCaseComments: ReviewComment[] | null = null;
    const reviewCases = current.review_cases.map((reviewCase) => {
      const comments = reviewCase.comments.map((comment) => (
        comment.id === commentId ? patchComment(comment) : comment
      ));

      if (reviewCase.id === current.current_review_case_id) {
        currentCaseComments = comments;
      }

      return { ...reviewCase, comments };
    });

    return {
      ...current,
      review_cases: reviewCases,
      review_counts: currentCaseComments ? countUnresolvedComments(currentCaseComments) : current.review_counts
    };
  });
}

export function useReviewMutations(selectedSubmissionId: number | null) {
  const queryClient = useQueryClient();
  const invalidateReview = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["admin", "review", "overview"] }),
      queryClient.invalidateQueries({ queryKey: ["admin", "review", "submissions"] }),
      queryClient.invalidateQueries({ queryKey: ["admin", "review", "check-matrix"] }),
      queryClient.invalidateQueries({ queryKey: ["admin", "review", "evidence"] }),
      queryClient.invalidateQueries({ queryKey: ["admin", "review", "timeline"] }),
      selectedSubmissionId
        ? queryClient.invalidateQueries({ queryKey: reviewKeys.submission(selectedSubmissionId) })
        : Promise.resolve(),
      selectedSubmissionId
        ? queryClient.invalidateQueries({ queryKey: reviewKeys.approvalGate(selectedSubmissionId) })
        : Promise.resolve()
    ]);
  };

  return {
    startReview: useMutation({
      mutationFn: ({ submissionId, note }: { submissionId: number; note?: string }) => (
        adminApi.startReviewSubmission(submissionId, note)
      ),
      onSuccess: invalidateReview
    }),
    enqueueReviewJob: useMutation({
      mutationFn: ({ submissionId, snapshotId }: { submissionId: number; snapshotId: number }) => (
        adminApi.enqueueReviewJob(submissionId, snapshotId)
      ),
      onSuccess: async (_job, variables) => {
        await Promise.all([
          queryClient.invalidateQueries({
            queryKey: reviewKeys.jobs(variables.submissionId, variables.snapshotId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.evidence(variables.submissionId, variables.snapshotId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.approvalGate(variables.submissionId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.timeline(variables.submissionId)
          })
        ]);
      }
    }),
    enqueueReviewCheckJob: useMutation({
      mutationFn: ({
        submissionId,
        snapshotId,
        checkId
      }: { submissionId: number; snapshotId: number; checkId: string }) => (
        adminApi.enqueueReviewCheckJob(submissionId, snapshotId, checkId)
      ),
      onSuccess: async (_job, variables) => {
        await Promise.all([
          queryClient.invalidateQueries({
            queryKey: reviewKeys.checkMatrix(variables.submissionId, variables.snapshotId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.jobs(variables.submissionId, variables.snapshotId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.evidence(variables.submissionId, variables.snapshotId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.approvalGate(variables.submissionId)
          }),
          queryClient.invalidateQueries({
            queryKey: reviewKeys.timeline(variables.submissionId)
          })
        ]);
      }
    }),
    waiveEvidence: useMutation({
      mutationFn: ({ evidenceRunId, reason }: { evidenceRunId: number; reason: string }) => (
        adminApi.createReviewEvidenceWaiver(evidenceRunId, reason)
      ),
      onSuccess: invalidateReview
    }),
    revokeEvidenceWaiver: useMutation({
      mutationFn: ({ evidenceRunId }: { evidenceRunId: number }) => (
        adminApi.revokeReviewEvidenceWaiver(evidenceRunId)
      ),
      onSuccess: invalidateReview
    }),
    addComment: useMutation({
      mutationFn: ({ caseId, payload }: { caseId: number; payload: ReviewCommentPayload }) => (
        adminApi.addReviewComment(caseId, payload)
      ),
      onSuccess: invalidateReview
    }),
    updateComment: useMutation({
      mutationFn: ({ commentId, payload }: { commentId: number; payload: ReviewCommentUpdatePayload }) => (
        adminApi.updateReviewComment(commentId, payload)
      ),
      onSuccess: invalidateReview
    }),
    resolveComment: useMutation({
      mutationFn: adminApi.resolveReviewComment,
      onMutate: async (commentId) => {
        if (!selectedSubmissionId) return undefined;

        await queryClient.cancelQueries({ queryKey: reviewKeys.submission(selectedSubmissionId) });
        const previous = queryClient.getQueryData<ReviewSubmissionDetail>(reviewKeys.submission(selectedSubmissionId));
        const resolvedAt = new Date().toISOString();

        patchCachedComment(queryClient, selectedSubmissionId, commentId, (comment) => ({
          ...comment,
          is_resolved: true,
          resolved_at: resolvedAt
        }));

        return { previous };
      },
      onError: (_error, _commentId, context) => {
        if (selectedSubmissionId && context?.previous) {
          queryClient.setQueryData(reviewKeys.submission(selectedSubmissionId), context.previous);
        }
      },
      onSettled: invalidateReview
    }),
    reopenComment: useMutation({
      mutationFn: adminApi.reopenReviewComment,
      onMutate: async (commentId) => {
        if (!selectedSubmissionId) return undefined;

        await queryClient.cancelQueries({ queryKey: reviewKeys.submission(selectedSubmissionId) });
        const previous = queryClient.getQueryData<ReviewSubmissionDetail>(reviewKeys.submission(selectedSubmissionId));

        patchCachedComment(queryClient, selectedSubmissionId, commentId, (comment) => ({
          ...comment,
          is_resolved: false,
          resolved_by: null,
          resolved_at: null
        }));

        return { previous };
      },
      onError: (_error, _commentId, context) => {
        if (selectedSubmissionId && context?.previous) {
          queryClient.setQueryData(reviewKeys.submission(selectedSubmissionId), context.previous);
        }
      },
      onSettled: invalidateReview
    }),
    approveCase: useMutation({
      mutationFn: ({ caseId, summary, force }: { caseId: number; summary?: string; force?: boolean }) => (
        adminApi.approveReviewCase(caseId, { summary, force })
      ),
      onSuccess: invalidateReview
    }),
    rejectCase: useMutation({
      mutationFn: ({ caseId, summary }: { caseId: number; summary?: string }) => (
        adminApi.rejectReviewCase(caseId, { summary })
      ),
      onSuccess: invalidateReview
    })
  };
}

export function isReviewOpen(submission: ReviewSubmission) {
  return submission.status === "submitted" || submission.status === "in_review";
}
