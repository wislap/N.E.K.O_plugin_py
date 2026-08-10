export interface SubmissionReviewProgress {
  phase: "checking" | "author_action" | "system_attention" | "awaiting_human" | "degraded_review" | "human_review" | "closed";
  next_actor: "system" | "author" | "reviewer" | "none";
  title: string;
  description: string;
  diagnostic_code?: string | null;
  automated_check?: {
    execution_state: "idle" | "queued" | "running";
    conclusion: "passed" | "failed" | "error" | "waived" | "stale" | null;
    finding_count: number;
  } | null;
}
