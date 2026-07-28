export type ReviewTimelineKind =
  | "draft_created"
  | "revision_created"
  | "submitted"
  | "check_queued"
  | "check_started"
  | "check_completed"
  | "check_failed"
  | "review_started"
  | "commented"
  | "comment_updated"
  | "comment_resolved"
  | "comment_reopened"
  | "waiver_created"
  | "waiver_revoked"
  | "approved"
  | "rejected"
  | "closed"
  | "reopened"
  | "withdrawn";

export type ReviewTimelineActorRole = "author" | "reviewer" | "system";
export type ReviewTimelineNextActor = ReviewTimelineActorRole | "none";

export interface ReviewTimelineItem {
  id: string;
  kind: ReviewTimelineKind;
  occurred_at: string;
  actor_role: ReviewTimelineActorRole;
  actor_id?: number | null;
  next_actor?: ReviewTimelineNextActor | null;
  submission_id: number;
  snapshot_id?: number | null;
  case_id?: number | null;
  check_id?: string | null;
  source_id: number;
  outcome?: string | null;
  finding_count?: number | null;
  detail?: string | null;
  metadata: Record<string, unknown>;
}
