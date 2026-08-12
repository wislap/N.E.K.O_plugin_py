import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
import { ExternalLink, FileCheck2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewComment, ReviewEvidenceRun } from "@/services/adminApi";

function severityClass(severity: ReviewComment["severity"]) {
  if (severity === "critical") return "border-red-500/30 bg-red-500/10 text-red-300";
  if (severity === "major") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  if (severity === "minor") return "border-blue-500/30 bg-blue-500/10 text-blue-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

function statusLabel(status: ReviewEvidenceRun["status"]) {
  if (status === "passed") return copy("admin:auto.reviewCheckPresentation.pass");
  if (status === "failed") return copy("admin:auto.reviewCheckPresentation.failed");
  return copy("admin:auto.reviewEvidencePanel.runError");
}

function statusClass(status: ReviewEvidenceRun["status"]) {
  if (status === "passed") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (status === "failed") return "border-red-500/30 bg-red-500/10 text-red-300";
  return "border-orange-500/30 bg-orange-500/10 text-orange-300";
}

function evidenceKindLabel(run: ReviewEvidenceRun) {
  if (run.check_id === "plugin.verify") return copy("admin:auto.reviewEvidencePanel.githubActionsVerificationEvidence");
  if (run.check_id === "python.ruff") return copy("admin:auto.reviewEvidencePanel.historyRuffCheckEvidence");
  return run.source === "deterministic" ? copy("admin:auto.reviewEvidencePanel.historicalAutomaticCheckingEvidence") : copy("admin:auto.reviewEvidencePanel.aiAssistedReview");
}

export function ReviewEvidencePanel({
  runs,
  isLoading,
  isError
}: {
  runs: ReviewEvidenceRun[];
  isLoading: boolean;
  isError: boolean;
}) {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2 text-base">
            <FileCheck2 className="h-4 w-4" />
            {copy("admin:auto.reviewEvidencePanel.validationEvidenceHistory")}
          </CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">
            {copy("admin:auto.reviewEvidencePanel.preservesImmutableReportingOfGithubActionsValidationAnd")}
          </p>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {isLoading && <Skeleton className="h-20 w-full" />}
        {isError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
            {copy("admin:auto.reviewEvidencePanel.githubActionsVerificationEvidenceReadFailed")}
          </div>
        )}
        {!isLoading && !isError && runs.length === 0 && (
          <div className="rounded-md border border-dashed p-4 text-sm text-muted-foreground">
            {copy("admin:auto.reviewEvidencePanel.thereIsNoCredibleEvidenceOfGithubActions")}
          </div>
        )}
        {runs.map((run) => (
          <div key={run.id} className="space-y-3 rounded-md border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-medium">
                  {run.check_id} · {evidenceKindLabel(run)}
                </div>
                <div className="text-xs text-muted-foreground">
                  {run.provider} · {run.config_version} · {formatDateTime(run.completed_at, currentLocale())}
                </div>
              </div>
              <Badge variant="outline" className={statusClass(run.status)}>
                {statusLabel(run.status)}
              </Badge>
            </div>
            {run.findings.length > 0 && (
              <div className="space-y-2">
                {run.findings.map((finding) => (
                  <div key={finding.id} className="rounded bg-muted/40 p-2 text-sm">
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <Badge variant="outline" className={severityClass(finding.severity)}>
                        {finding.severity}
                      </Badge>
                      <span>{finding.tool}{finding.rule_id ? `/${finding.rule_id}` : ""}</span>
                      {finding.target_path && (
                        <span className="font-mono">
                          {finding.target_path}{finding.start_line ? `:${finding.start_line}` : ""}
                        </span>
                      )}
                    </div>
                    <p className="mt-2 whitespace-pre-wrap">{finding.message}</p>
                  </div>
                ))}
              </div>
            )}
            {run.details_url && (
              <Button asChild variant="outline" size="sm">
                <a href={run.details_url} target="_blank" rel="noreferrer">
                  <ExternalLink className="mr-2 h-4 w-4" />
                  {copy("admin:auto.reviewEvidencePanel.viewEvidenceSources")}
                </a>
              </Button>
            )}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
