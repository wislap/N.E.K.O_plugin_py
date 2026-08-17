import { copy } from "../../i18n/index.js";
import { CheckCircle2, GitCompareArrows, TriangleAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type {
  ReviewFindingCheckDiff,
  ReviewFindingDiff,
  ReviewFindingDiffItem,
} from "@/services/reviewFindingDiff";

function FindingList({
  findings,
  emptyLabel,
}: {
  findings: ReviewFindingDiffItem[];
  emptyLabel: string;
}) {
  if (findings.length === 0) {
    return <p className="text-xs text-muted-foreground">{emptyLabel}</p>;
  }
  return (
    <div className="space-y-2">
      {findings.map((finding) => (
        <div key={finding.id} className="rounded-md border bg-background/30 p-2 text-sm">
          <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
            <span>{finding.tool}{finding.rule_id ? `/${finding.rule_id}` : ""}</span>
            {finding.target_path && (
              <span className="font-mono">
                {finding.target_path}{finding.start_line ? `:${finding.start_line}` : ""}
              </span>
            )}
          </div>
          <p className="mt-1 whitespace-pre-wrap">{finding.message}</p>
        </div>
      ))}
    </div>
  );
}

function ComparableCheck({ check }: { check: ReviewFindingCheckDiff }) {
  return (
    <div className="space-y-3 rounded-lg border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium">{check.check_id}</span>
        <div className="flex flex-wrap gap-2 text-xs">
          <Badge variant="outline" className="border-red-500/30 text-red-300">
            {copy("review:auto.reviewFindingDiffPanel.newValue", { value1: check.new_findings.length })}
          </Badge>
          <Badge variant="outline" className="border-amber-500/30 text-amber-300">
            {copy("review:auto.reviewFindingDiffPanel.stillPresentValue", { value1: check.persistent_findings.length })}
          </Badge>
          <Badge variant="outline" className="border-emerald-500/30 text-emerald-300">
            {copy("review:auto.reviewFindingDiffPanel.resolvedValue", { value1: check.resolved_findings.length })}
          </Badge>
        </div>
      </div>
      {check.config_changed && (
        <p className="text-xs text-amber-300">
          {copy("review:auto.reviewFindingDiffPanel.theTwoChecksUseDifferentRuleVersionsAnd")}
        </p>
      )}
      <details open={check.new_findings.length > 0}>
        <summary className="cursor-pointer text-sm font-medium text-red-300">
          {copy("review:auto.reviewFindingDiffPanel.newValue", { value1: check.new_findings.length })}
        </summary>
        <div className="mt-2">
          <FindingList findings={check.new_findings} emptyLabel={copy("review:auto.reviewFindingDiffPanel.thereAreNoNewQuestionsThisTime")} />
        </div>
      </details>
      <details open={check.persistent_findings.length > 0}>
        <summary className="cursor-pointer text-sm font-medium text-amber-300">
          {copy("review:auto.reviewFindingDiffPanel.stillPresentValue", { value1: check.persistent_findings.length })}
        </summary>
        <div className="mt-2">
          <FindingList findings={check.persistent_findings} emptyLabel={copy("review:auto.reviewFindingDiffPanel.theOldIssuesHaveAllBeenResolved")} />
        </div>
      </details>
      <details>
        <summary className="cursor-pointer text-sm font-medium text-emerald-300">
          {copy("review:auto.reviewFindingDiffPanel.resolvedValue", { value1: check.resolved_findings.length })}
        </summary>
        <div className="mt-2">
          <FindingList findings={check.resolved_findings} emptyLabel={copy("review:auto.reviewFindingDiffPanel.thereAreNoResolvedIssuesYet")} />
        </div>
      </details>
    </div>
  );
}

export function ReviewFindingDiffPanel({
  diff,
  isLoading = false,
  isError = false,
}: {
  diff?: ReviewFindingDiff | null;
  isLoading?: boolean;
  isError?: boolean;
}) {
  if (isLoading) {
    return <div className="rounded-lg border p-4 text-sm text-muted-foreground">{copy("review:auto.reviewFindingDiffPanel.comparingRevision")}</div>;
  }
  if (isError) {
    return (
      <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
        {copy("review:auto.reviewFindingDiffPanel.revisionCheckResultComparisonFailedToLoad")}
      </div>
    );
  }
  if (!diff || diff.checks.length === 0) return null;
  return (
    <section className="space-y-3 rounded-xl border border-blue-500/20 bg-blue-500/5 p-4">
      <div>
        <h3 className="flex items-center gap-2 font-semibold">
          <GitCompareArrows className="h-4 w-4 text-blue-300" />
          {copy("review:auto.reviewFindingDiffPanel.revisionCheckForChanges")}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          {copy("review:auto.reviewFindingDiffPanel.revisionValue", { value1: diff.current_revision_number })}
          {diff.previous_revision_number
            ? copy("review:auto.reviewFindingDiffPanel.compareRevisionValue", { value1: diff.previous_revision_number })
            : copy("review:auto.reviewFindingDiffPanel.firstInspection")}
        </p>
      </div>
      {diff.checks.map((check) => {
        if (check.comparison === "comparable") {
          return <ComparableCheck key={check.check_id} check={check} />;
        }
        const currentUnavailable = check.comparison === "current_unavailable";
        const message = check.comparison === "first_revision"
          ? copy("review:auto.reviewFindingDiffPanel.thisIsAFirstCheckAndThereIs")
          : currentUnavailable
            ? copy("review:auto.reviewFindingDiffPanel.theCurrentCheckHasNotCompletedSuccessfullyAnd")
            : copy("review:auto.reviewFindingDiffPanel.thereAreNoComparableValidReportsFromThe");
        return (
          <div key={check.check_id} className="rounded-lg border p-3">
            <div className="flex items-center gap-2">
              {currentUnavailable
                ? <TriangleAlert className="h-4 w-4 text-amber-300" />
                : <CheckCircle2 className="h-4 w-4 text-blue-300" />}
              <span className="font-medium">{check.check_id}</span>
            </div>
            <p className="mt-2 text-sm text-muted-foreground">{message}</p>
            {check.current_findings.length > 0 && (
              <details className="mt-3">
                <summary className="cursor-pointer text-sm">
                  {copy("review:auto.reviewFindingDiffPanel.viewCurrentIssuesValue", { value1: check.current_findings.length })}
                </summary>
                <div className="mt-2">
                  <FindingList findings={check.current_findings} emptyLabel="" />
                </div>
              </details>
            )}
          </div>
        );
      })}
    </section>
  );
}
