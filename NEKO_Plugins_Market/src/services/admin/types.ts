export type {
  DashboardStats,
  LogStats,
  Plugin,
  SystemSetting,
  User
} from "@/services/types";
import type { PaginatedResponse } from "@/services/types";
import type { ReviewJobStatus } from "@/admin/reviewJobStatus";
import type { ReviewApprovalStatus } from "@/admin/reviewApprovalStatus";
import type {
  ReviewCheckConclusion,
  ReviewCheckExecutionState
} from "@/admin/reviewCheckState";
import type { ReviewWorkerActivity, ReviewWorkerHealth } from "@/admin/reviewWorkerState";
import type { SubmissionReviewProgress } from "@/lib/review-progress";
import type { ReviewFindingThreadSummary } from "@/services/conversations";
import type { ReviewDecision, ReviewTerminalKind } from "@/admin/reviewTerminalState";

export type {
  ReviewCheckConclusion,
  ReviewCheckExecutionState
} from "@/admin/reviewCheckState";
export type { ReviewWorkerActivity, ReviewWorkerHealth } from "@/admin/reviewWorkerState";
export type { ReviewDecision, ReviewTerminalKind } from "@/admin/reviewTerminalState";

export interface UserPermissions {
  user_id: number;
  username: string;
  permissions: string[];
}

export interface Category {
  id: number;
  name: string;
  slug: string;
  description?: string | null;
  icon?: string | null;
  sort_order: number;
  plugin_count?: number;
  created_at: string;
  updated_at: string;
}

export interface ZoneAdminItem {
  id: number;
  name: string;
  slug: string;
  description?: string | null;
  icon?: string | null;
  color?: string | null;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface ServerKeyPair {
  id: number;
  name: string;
  public_key: string;
  is_default: boolean;
  is_active: boolean;
  created_at: string;
  activated_at?: string | null;
  deactivated_at?: string | null;
}

export interface ReviewOverview {
  draft: number;
  submitted: number;
  in_review: number;
  closed: number;
  approved: number;
  rejected: number;
  unresolved_critical: number;
  unresolved_major: number;
}

export interface ReviewSubmissionSnapshot {
  id: number;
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
  short_description?: string | null;
  zone_slug?: string | null;
  tags: string[];
  created_at: string;
}

export interface ReviewCounts {
  critical: number;
  major: number;
  minor: number;
  nitpick: number;
  unresolved: number;
}

export interface ReviewGateIssue {
  code: string;
  message: string;
  count?: number | null;
  overrideable: boolean;
}

export interface ReviewEvidenceWaiver {
  id: number;
  evidence_run_id: number;
  actor_id: number;
  reason: string;
  created_at: string;
  revoked_at?: string | null;
  revoked_by?: number | null;
}

export interface ReviewApprovalGate {
  status: ReviewApprovalStatus;
  can_approve: boolean;
  override_allowed: boolean;
  automated_check: {
    state: "not_started" | "queued" | "running" | "passed" | "failed" | "error";
    finding_count: number;
    evidence_run_id?: number | null;
    waiver?: ReviewEvidenceWaiver | null;
    waiver_eligible: boolean;
  };
  checks: ReviewCheckRow[];
  human_review: ReviewCounts;
  blockers: ReviewGateIssue[];
  warnings: ReviewGateIssue[];
}

export interface ReviewSubmission {
  id: number;
  plugin_id?: number | null;
  author_id: number;
  author_name?: string | null;
  status: "draft" | "submitted" | "in_review" | "closed";
  decision?: ReviewDecision | null;
  terminal_kind?: ReviewTerminalKind | null;
  current_snapshot_id?: number | null;
  current_review_case_id?: number | null;
  current_snapshot?: ReviewSubmissionSnapshot | null;
  review_counts: ReviewCounts;
  review_progress?: SubmissionReviewProgress | null;
  created_at: string;
  updated_at: string;
  submitted_at?: string | null;
  closed_at?: string | null;
}

export interface ReviewSubmissionFacets {
  reviewer: number;
  author: number;
  system: number;
  approved: number;
  rejected: number;
  author_withdrawn: number;
  reviewer_closed: number;
  superseded: number;
  unknown: number;
}

export interface ReviewSubmissionPage extends PaginatedResponse<ReviewSubmission> {
  facets: ReviewSubmissionFacets;
}

export interface ReviewComment {
  id: number;
  case_id: number;
  author_id: number;
  severity: "critical" | "major" | "minor" | "nitpick";
  target_area: "ownership" | "metadata" | "code" | "security" | "packaging" | "license" | "docs" | "release" | "other";
  target_ref?: string | null;
  body: string;
  is_resolved: boolean;
  resolved_by?: number | null;
  resolved_at?: string | null;
  created_at: string;
  updated_at: string;
  thread?: ReviewFindingThreadSummary | null;
}

export interface ReviewCase {
  id: number;
  submission_id: number;
  snapshot_id: number;
  status: "open" | "closed";
  decision?: ReviewSubmission["decision"];
  opened_by?: number | null;
  closed_by?: number | null;
  decision_summary?: string | null;
  opened_at: string;
  closed_at?: string | null;
  comments: ReviewComment[];
}

export interface ReviewEvent {
  id: number;
  submission_id: number;
  case_id?: number | null;
  actor_id?: number | null;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface ReviewSubmissionDetail extends ReviewSubmission {
  snapshots: ReviewSubmissionSnapshot[];
  review_cases: ReviewCase[];
  events: ReviewEvent[];
}

export interface ReviewEvidenceFinding {
  id: number;
  tool: string;
  rule_id?: string | null;
  severity: ReviewComment["severity"];
  target_path?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  message: string;
  fingerprint?: string | null;
}

export interface ReviewEvidenceRun {
  id: number;
  snapshot_id: number;
  check_id: string;
  source: "deterministic" | "ai";
  provider: string;
  external_run_id: string;
  commit_sha: string;
  status: "passed" | "failed" | "error";
  config_version: string;
  report_digest: string;
  details_url?: string | null;
  completed_at: string;
  created_at: string;
  findings: ReviewEvidenceFinding[];
}

export interface ReviewEvidenceCollection {
  snapshot_id: number;
  commit_sha?: string | null;
  runs: ReviewEvidenceRun[];
}

export interface ReviewJob {
  id: number;
  snapshot_id: number;
  check_id: string;
  requested_by: number;
  evidence_run_id?: number | null;
  status: ReviewJobStatus;
  attempt_count: number;
  failure_message?: string | null;
  diagnostic_code?: string | null;
  details_url?: string | null;
  created_at: string;
  updated_at: string;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface ReviewCheckRow {
  check_id: string;
  label: string;
  category: string;
  required: boolean;
  blocking: boolean;
  waivable: boolean;
  waiver_eligible: boolean;
  execution_state: ReviewCheckExecutionState;
  conclusion: ReviewCheckConclusion | null;
  finding_count: number;
  job_id?: number | null;
  evidence_run_id?: number | null;
  config_version?: string | null;
  completed_at?: string | null;
  waiver?: ReviewEvidenceWaiver | null;
  failure_message?: string | null;
  attempt_count?: number;
  max_attempts?: number;
  next_retry_at?: string | null;
  diagnostic_code?: string | null;
  diagnostic_message?: string | null;
  details_url?: string | null;
  last_checked_at?: string | null;
}

export interface ReviewCheckMatrix {
  snapshot_id: number;
  commit_sha: string;
  checks: ReviewCheckRow[];
}

export interface ReviewMaintenanceStats {
  job_count: number;
  evidence_run_count: number;
  finding_count: number;
  waiver_count: number;
  cleanup_eligible_job_count: number;
  cleanup_eligible_evidence_run_count: number;
  keep_runs_per_snapshot: number;
  job_retention_days: number;
  evidence_retention_days: number;
}

export interface ReviewWorkerOperations {
  worker_id: string;
  health: ReviewWorkerHealth;
  activity: ReviewWorkerActivity;
  current_job_id?: number | null;
  started_at: string;
  last_seen_at: string;
  stopped_at?: string | null;
}

export interface ReviewActiveJobOperations {
  job_id: number;
  snapshot_id: number;
  check_id: string;
  worker_id?: string | null;
  started_at?: string | null;
  lease_expires_at?: string | null;
}

export interface ReviewOperations {
  generated_at: string;
  queue: {
    queued: number;
    running: number;
    completed_last_24h: number;
    failed_last_24h: number;
    terminal_last_24h: number;
    failure_rate_last_24h: number;
    oldest_queued_at?: string | null;
    retry_scheduled?: number;
    next_retry_at?: string | null;
  };
  active_jobs: ReviewActiveJobOperations[];
  workers: ReviewWorkerOperations[];
  maintenance: ReviewMaintenanceStats;
}

export interface ReviewCommentPayload {
  severity: ReviewComment["severity"];
  target_area: ReviewComment["target_area"];
  target_ref?: string | null;
  body: string;
}
export type ReviewCommentUpdatePayload = Partial<ReviewCommentPayload>;

export type CategoryPayload = Omit<Category, "id" | "plugin_count" | "created_at" | "updated_at">;
export type ZonePayload = Omit<ZoneAdminItem, "id" | "created_at" | "updated_at">;
