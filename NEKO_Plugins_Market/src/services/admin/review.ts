import { del, post, request } from "@/services/http/client";
import type { ReviewFindingDiff } from "@/services/reviewFindingDiff";
import type { ReviewTimelineItem } from "@/services/reviewTimeline";
import type {
  ReviewComment,
  ReviewCommentPayload,
  ReviewCommentUpdatePayload,
  ReviewApprovalGate,
  ReviewCheckMatrix,
  ReviewEvidenceCollection,
  ReviewEvidenceWaiver,
  ReviewJob,
  ReviewMaintenanceStats,
  ReviewOperations,
  ReviewOverview,
  ReviewSubmission,
  ReviewSubmissionPage,
  ReviewSubmissionDetail
} from "@/services/admin/types";

export function getReviewMaintenanceStats() {
  return request<ReviewMaintenanceStats>("/admin/review/maintenance/stats");
}

export function getReviewOperations() {
  return request<ReviewOperations>("/admin/review/operations");
}

export function getReviewOverview() {
  return request<ReviewOverview>("/admin/review/overview");
}

export function getReviewSubmissions(params: {
  q?: string;
  scope?: "open" | "archive";
  responsibility?: "reviewer" | "author" | "system";
  terminal_kind?: NonNullable<ReviewSubmission["terminal_kind"]>;
  status?: ReviewSubmission["status"];
  decision?: NonNullable<ReviewSubmission["decision"]>;
  severity?: ReviewComment["severity"];
  unresolved_only?: boolean;
  page?: number;
  page_size?: number;
} = {}) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null) {
      search.set(key, String(value));
    }
  });
  const query = search.toString();
  return request<ReviewSubmissionPage>(`/admin/review/submissions${query ? `?${query}` : ""}`);
}

export function getReviewSubmission(submissionId: number) {
  return request<ReviewSubmissionDetail>(`/admin/review/submissions/${submissionId}`);
}

export function getReviewTimeline(submissionId: number, limit = 200) {
  return request<ReviewTimelineItem[]>(
    `/admin/review/submissions/${submissionId}/timeline?limit=${limit}`
  );
}

export function getReviewApprovalGate(submissionId: number) {
  return request<ReviewApprovalGate>(
    `/admin/review/submissions/${submissionId}/approval-gate`
  );
}

export function getReviewEvidence(submissionId: number, snapshotId: number) {
  return request<ReviewEvidenceCollection>(
    `/admin/review/submissions/${submissionId}/snapshots/${snapshotId}/evidence`
  );
}

export function getReviewFindingDiff(submissionId: number, snapshotId: number) {
  return request<ReviewFindingDiff>(
    `/admin/review/submissions/${submissionId}/snapshots/${snapshotId}/finding-diff`
  );
}

export function getReviewCheckMatrix(submissionId: number, snapshotId: number) {
  return request<ReviewCheckMatrix>(
    `/admin/review/submissions/${submissionId}/snapshots/${snapshotId}/check-matrix`
  );
}

export function getReviewJobs(submissionId: number, snapshotId: number) {
  return request<ReviewJob[]>(
    `/admin/review/submissions/${submissionId}/snapshots/${snapshotId}/jobs`
  );
}

export function enqueueReviewJob(submissionId: number, snapshotId: number) {
  return post<ReviewJob>(
    `/admin/review/submissions/${submissionId}/snapshots/${snapshotId}/jobs`
  );
}

export function enqueueReviewCheckJob(
  submissionId: number,
  snapshotId: number,
  checkId: string
) {
  return post<ReviewJob>(
    `/admin/review/submissions/${submissionId}/snapshots/${snapshotId}/checks/${encodeURIComponent(checkId)}/jobs`
  );
}

export function createReviewEvidenceWaiver(evidenceRunId: number, reason: string) {
  return post<ReviewEvidenceWaiver>(
    `/admin/review/evidence/${evidenceRunId}/waiver`,
    { reason }
  );
}

export function revokeReviewEvidenceWaiver(evidenceRunId: number) {
  return del<ReviewEvidenceWaiver>(
    `/admin/review/evidence/${evidenceRunId}/waiver`
  );
}

export function startReviewSubmission(submissionId: number, note?: string) {
  return post<ReviewSubmission>(`/admin/review/submissions/${submissionId}/start`, { note: note || null });
}

export function addReviewComment(caseId: number, payload: ReviewCommentPayload) {
  return post<ReviewComment>(`/admin/review/cases/${caseId}/comments`, payload);
}

export function updateReviewComment(commentId: number, payload: ReviewCommentUpdatePayload) {
  return request<ReviewComment>(`/admin/review/comments/${commentId}`, {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

export function resolveReviewComment(commentId: number) {
  return post<ReviewComment>(`/admin/review/comments/${commentId}/resolve`);
}

export function reopenReviewComment(commentId: number) {
  return post<ReviewComment>(`/admin/review/comments/${commentId}/reopen`);
}

export function approveReviewCase(caseId: number, payload: { summary?: string | null; force?: boolean } = {}) {
  return post<ReviewSubmission>(`/admin/review/cases/${caseId}/approve`, {
    summary: payload.summary || null,
    force: Boolean(payload.force)
  });
}

export function rejectReviewCase(caseId: number, payload: { summary?: string | null } = {}) {
  return post<ReviewSubmission>(`/admin/review/cases/${caseId}/reject`, {
    summary: payload.summary || null
  });
}
