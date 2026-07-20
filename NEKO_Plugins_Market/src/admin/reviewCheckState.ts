export type ReviewCheckExecutionState =
  | "idle"
  | "queued"
  | "running";

export type ReviewCheckConclusion =
  | "passed"
  | "failed"
  | "error"
  | "waived"
  | "stale";
