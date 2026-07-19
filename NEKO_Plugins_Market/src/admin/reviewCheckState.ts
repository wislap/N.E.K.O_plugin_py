export type ReviewCheckState =
  | "not_started"
  | "queued"
  | "running"
  | "passed"
  | "failed"
  | "error"
  | "waived"
  | "stale";
