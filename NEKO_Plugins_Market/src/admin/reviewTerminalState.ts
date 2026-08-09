export type ReviewDecision = "approved" | "rejected" | "canceled" | "superseded";

export type ReviewTerminalKind =
  | "approved"
  | "rejected"
  | "author_withdrawn"
  | "reviewer_closed"
  | "superseded"
  | "unknown";
