import { post, request } from "./http/client";
import type { PaginatedResponse } from "./types";
import type { SubmissionReviewProgress } from "@/lib/review-progress";
import type { ReviewFindingThreadSummary } from "@/services/conversations";
import type { ReviewFindingDiff } from "@/services/reviewFindingDiff";
import type { ReviewTimelineItem } from "@/services/reviewTimeline";

export interface SubmissionDraftCreateRequest {
  repo_url: string;
  plugin_name: string;
  plugin_slug: string;
  description?: string;
  short_description?: string;
  icon_url?: string;
  zone_slug?: string;
  tags?: string[];
  submitted_ref?: string;
  resolved_commit?: string;
  commit_url?: string;
  license_name?: string;
  metadata?: Record<string, unknown>;
}

export interface RepositoryPreview {
  resolved_commit: string;
  submitted_ref: string;
  commit_url: string;
  plugin_id?: string | null;
  plugin_name?: string | null;
  description?: string | null;
  short_description?: string | null;
  license_name?: string | null;
  workflow_status: "available" | "missing" | "disabled" | "unknown";
  warnings: string[];
}

export interface SubmissionRevisionRequest {
  base_snapshot_id: number;
  repo_url?: string;
  plugin_name?: string;
  plugin_slug?: string;
  description?: string | null;
  short_description?: string | null;
  icon_url?: string | null;
  zone_slug?: string | null;
  tags?: string[];
  submitted_ref?: string | null;
  resolved_commit?: string | null;
  commit_url?: string | null;
  license_name?: string | null;
  metadata?: Record<string, unknown>;
  note: string;
}

export interface PluginSubmissionSnapshot {
  id: number;
  submission_id: number;
  revision_number: number;
  repo_url: string;
  repo_owner?: string | null;
  repo_name?: string | null;
  submitted_ref?: string | null;
  resolved_commit?: string | null;
  commit_url?: string | null;
  actions_run_url?: string | null;
  artifact_url?: string | null;
  license_name?: string | null;
  plugin_name: string;
  plugin_slug: string;
  description?: string | null;
  short_description?: string | null;
  icon_url?: string | null;
  zone_slug?: string | null;
  tags: string[];
  metadata?: Record<string, unknown>;
  created_at: string;
}

export interface SubmissionReviewCounts {
  critical: number;
  major: number;
  minor: number;
  nitpick: number;
  unresolved: number;
}

export interface SubmissionReviewFinding {
  id: number;
  tool: string;
  rule_id?: string | null;
  severity: "critical" | "major" | "minor" | "nitpick";
  target_path?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  message: string;
}

export interface SubmissionReviewEvidenceRun {
  id: number;
  snapshot_id: number;
  check_id: string;
  status: "passed" | "failed" | "error";
  completed_at: string;
  findings: SubmissionReviewFinding[];
}

export interface SubmissionReviewEvidenceCollection {
  snapshot_id: number;
  source_snapshot_id: number;
  reuse_reason?: "same_target_metadata_revision" | null;
  commit_sha?: string | null;
  runs: SubmissionReviewEvidenceRun[];
}

export interface SubmissionReviewCheck {
  check_id: string;
  label: string;
  category: string;
  required: boolean;
  blocking: boolean;
  waivable: boolean;
  execution_state: "idle" | "queued" | "running";
  conclusion: "passed" | "failed" | "error" | "waived" | "stale" | null;
  finding_count: number;
  attempt_count?: number;
  max_attempts?: number;
  next_retry_at?: string | null;
  completed_at?: string | null;
  diagnostic_code?: string | null;
  diagnostic_message?: string | null;
  details_url?: string | null;
  last_checked_at?: string | null;
}

export interface SubmissionReviewCheckMatrix {
  snapshot_id: number;
  commit_sha: string;
  checks: SubmissionReviewCheck[];
}

export interface SubmissionReviewComment {
  id: number;
  case_id: number;
  author_id: number;
  severity: "critical" | "major" | "minor" | "nitpick";
  target_area:
    | "ownership"
    | "metadata"
    | "code"
    | "security"
    | "packaging"
    | "license"
    | "docs"
    | "release"
    | "other";
  target_ref?: string | null;
  body: string;
  is_resolved: boolean;
  resolved_by?: number | null;
  resolved_at?: string | null;
  created_at: string;
  updated_at: string;
  thread?: ReviewFindingThreadSummary | null;
}

export interface SubmissionReviewCase {
  id: number;
  submission_id: number;
  snapshot_id: number;
  status: "open" | "closed";
  decision?: PluginSubmission["decision"];
  opened_by?: number | null;
  closed_by?: number | null;
  decision_summary?: string | null;
  opened_at: string;
  closed_at?: string | null;
  comments: SubmissionReviewComment[];
}

export interface SubmissionReviewEvent {
  id: number;
  submission_id: number;
  case_id?: number | null;
  actor_id?: number | null;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface PluginSubmission {
  id: number;
  plugin_id?: number | null;
  author_id: number;
  status: "draft" | "submitted" | "in_review" | "closed";
  decision?: "approved" | "rejected" | "canceled" | "superseded" | null;
  current_snapshot_id?: number | null;
  current_review_case_id?: number | null;
  current_snapshot?: PluginSubmissionSnapshot | null;
  current_review_case?: SubmissionReviewCase | null;
  review_counts: SubmissionReviewCounts;
  review_progress?: SubmissionReviewProgress;
  created_at: string;
  updated_at: string;
  submitted_at?: string | null;
  closed_at?: string | null;
}

export interface PluginSubmissionDetail extends PluginSubmission {
  snapshots: PluginSubmissionSnapshot[];
  review_cases: SubmissionReviewCase[];
  events: SubmissionReviewEvent[];
}

export interface SubmissionWorkspaceOverview {
  action_required: boolean;
  action_count: number;
  automatic_action_count: number;
  current_feedback_action_count: number;
  automatic_attention_count: number;
  unresolved_feedback_count: number;
  current_revision: number;
  next_actor: "system" | "author" | "reviewer" | "none";
  last_meaningful_at?: string | null;
}

export interface SubmissionWorkspaceFeedbackItem {
  id: number;
  case_id: number;
  snapshot_id: number;
  revision_number: number;
  severity: SubmissionReviewComment["severity"];
  target_area: SubmissionReviewComment["target_area"];
  target_ref?: string | null;
  body: string;
  is_resolved: boolean;
  disposition:
    "current_action" | "awaiting_recheck" | "resolved" | "historical";
  actionable: boolean;
  superseded_by_revision?: number | null;
  created_at: string;
  updated_at: string;
  thread?: ReviewFindingThreadSummary | null;
}

export interface SubmissionWorkspaceRevision {
  snapshot: PluginSubmissionSnapshot;
  review_status?: "open" | "closed" | null;
  decision?: PluginSubmission["decision"];
  decision_summary?: string | null;
  unresolved_feedback_count: number;
}

export interface SubmissionWorkspaceActivityGroup {
  id: string;
  importance: "important" | "technical";
  kind: ReviewTimelineItem["kind"];
  actor_role: ReviewTimelineItem["actor_role"];
  started_at: string;
  ended_at: string;
  raw_count: number;
  items: ReviewTimelineItem[];
}

export interface SubmissionWorkspace {
  submission: PluginSubmission;
  overview: SubmissionWorkspaceOverview;
  automated_review: {
    matrix?: SubmissionReviewCheckMatrix | null;
    evidence?: SubmissionReviewEvidenceCollection | null;
    finding_diff?: ReviewFindingDiff | null;
  };
  feedback: SubmissionWorkspaceFeedbackItem[];
  revisions: SubmissionWorkspaceRevision[];
  activity: {
    raw_count: number;
    total_raw_count: number;
    has_more: boolean;
    next_cursor?: string | null;
    groups: SubmissionWorkspaceActivityGroup[];
  };
}

export const submissionsApi = {
  repositoryPreview(repoUrl: string, submittedRef?: string) {
    return post<RepositoryPreview>("/review/submissions/repository-preview", {
      repo_url: repoUrl,
      submitted_ref: submittedRef || null,
    });
  },

  createDraft(data: SubmissionDraftCreateRequest) {
    return post<PluginSubmission>("/review/submissions/drafts", data);
  },

  submit(submissionId: number, note?: string) {
    return post<PluginSubmission>(
      `/review/submissions/${submissionId}/submit`,
      { note: note || null },
    );
  },

  mine(page = 1) {
    return request<PaginatedResponse<PluginSubmission>>(
      `/review/submissions/mine?page=${page}&page_size=100`,
    );
  },

  detail(submissionId: number) {
    return request<PluginSubmissionDetail>(
      `/review/submissions/${submissionId}`,
    );
  },

  workspace(submissionId: number, activityCursor?: string | null) {
    const query = activityCursor
      ? `?activity_cursor=${encodeURIComponent(activityCursor)}`
      : "";
    return request<SubmissionWorkspace>(
      `/review/submissions/${submissionId}/workspace${query}`,
    );
  },

  timeline(submissionId: number, limit = 200, cursor?: string | null) {
    const cursorQuery = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    return request<ReviewTimelineItem[]>(
      `/review/submissions/${submissionId}/timeline?limit=${limit}${cursorQuery}`,
    );
  },

  createRevision(submissionId: number, data: SubmissionRevisionRequest) {
    return post<PluginSubmissionDetail>(
      `/review/submissions/${submissionId}/revision`,
      data,
    );
  },

  evidence(submissionId: number, snapshotId: number) {
    return request<SubmissionReviewEvidenceCollection>(
      `/review/submissions/${submissionId}/snapshots/${snapshotId}/evidence`,
    );
  },

  findingDiff(submissionId: number, snapshotId: number) {
    return request<ReviewFindingDiff>(
      `/review/submissions/${submissionId}/snapshots/${snapshotId}/finding-diff`,
    );
  },

  checkMatrix(submissionId: number, snapshotId: number) {
    return request<SubmissionReviewCheckMatrix>(
      `/review/submissions/${submissionId}/snapshots/${snapshotId}/check-matrix`,
    );
  },

  enqueueCheck(submissionId: number, snapshotId: number, checkId: string) {
    return post<SubmissionReviewCheckMatrix>(
      `/review/submissions/${submissionId}/snapshots/${snapshotId}/checks/${encodeURIComponent(checkId)}/jobs`,
      {},
    );
  },

  withdraw(submissionId: number, note?: string) {
    return post<PluginSubmission>(
      `/review/submissions/${submissionId}/withdraw`,
      {
        note: note || null,
      },
    );
  },

  async createAndSubmit(data: SubmissionDraftCreateRequest, note?: string) {
    const draft = await this.createDraft(data);
    return this.submit(draft.id, note);
  },
};
