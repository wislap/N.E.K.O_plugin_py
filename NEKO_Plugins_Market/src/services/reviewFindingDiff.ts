export type ReviewFindingComparison =
  | "comparable"
  | "first_revision"
  | "baseline_unavailable"
  | "current_unavailable";

export interface ReviewFindingDiffItem {
  id: number;
  tool: string;
  rule_id?: string | null;
  severity: "critical" | "major" | "minor" | "nitpick";
  target_path?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  message: string;
}

export interface ReviewFindingCheckDiff {
  check_id: string;
  comparison: ReviewFindingComparison;
  current_run_id?: number | null;
  previous_run_id?: number | null;
  config_changed: boolean;
  new_findings: ReviewFindingDiffItem[];
  persistent_findings: ReviewFindingDiffItem[];
  resolved_findings: ReviewFindingDiffItem[];
  current_findings: ReviewFindingDiffItem[];
}

export interface ReviewFindingDiff {
  submission_id: number;
  current_snapshot_id: number;
  current_revision_number: number;
  previous_snapshot_id?: number | null;
  previous_revision_number?: number | null;
  checks: ReviewFindingCheckDiff[];
}
