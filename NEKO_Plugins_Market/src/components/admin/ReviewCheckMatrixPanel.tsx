import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
import { ExternalLink, LoaderCircle, Play, RotateCcw, TableProperties } from "lucide-react";
import {
  reviewCheckAction,
  reviewCheckBadgePresentation,
  reviewCheckRetryPresentation
} from "@/admin/reviewCheckPresentation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { VerificationDiagnosticGuide } from "@/components/review/VerificationDiagnosticGuide";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewCheckMatrix } from "@/services/adminApi";

export function ReviewCheckMatrixPanel({
  matrix,
  isLoading,
  isError,
  pendingCheckId,
  onRun
}: {
  matrix?: ReviewCheckMatrix;
  isLoading: boolean;
  isError: boolean;
  pendingCheckId: string | null;
  onRun: (checkId: string) => void;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <TableProperties className="h-4 w-4" />
          {copy("admin:auto.reviewCheckMatrixPanel.auditCheckMatrix")}
        </CardTitle>
        <p className="text-xs text-muted-foreground">
          {copy("admin:auto.reviewCheckMatrixPanel.marketOnlyReadsTheGithubActionsVerificationEvidence")}
        </p>
      </CardHeader>
      <CardContent className="space-y-3">
        {isLoading && <Skeleton className="h-24 w-full" />}
        {isError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">
            {copy("admin:auto.reviewCheckMatrixPanel.checkMatrixReadFailedToAvoidMisRelease")}
          </div>
        )}
        {matrix?.checks.map((check) => {
          const retry = reviewCheckRetryPresentation(check);
          const {
            diagnostic,
            verificationDegraded,
            execution,
            conclusion,
          } = reviewCheckBadgePresentation({
            ...check,
          });
          const action = reviewCheckAction(
            check.execution_state,
            check.conclusion,
            diagnostic.refreshAudience,
          );
          const optionalVerification = check.check_id === "plugin.verify";
          const pending = pendingCheckId === check.check_id;
          return (
            <div key={check.check_id} className="grid gap-3 rounded-md border p-3 lg:grid-cols-[minmax(0,1fr)_auto_auto] lg:items-center">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{diagnostic.label}</span>
                  <Badge variant="outline">{check.category}</Badge>
                  {verificationDegraded ? (
                    <Badge variant="outline">{copy("admin:auto.reviewCheckMatrixPanel.manualReviewDowngraded")}</Badge>
                  ) : optionalVerification ? (
                    <Badge variant="outline">{copy("admin:auto.reviewCheckMatrixPanel.optionalEnhancements")}</Badge>
                  ) : (
                    <>
                      {check.required && <Badge variant="outline">{copy("admin:auto.reviewCheckMatrixPanel.required")}</Badge>}
                      {check.blocking && <Badge variant="outline">{copy("admin:auto.reviewCheckMatrixPanel.participateInGateControl")}</Badge>}
                    </>
                  )}
                  {check.waivable && <Badge variant="outline">{copy("admin:auto.reviewCheckMatrixPanel.exempt")}</Badge>}
                </div>
                <div className="mt-2 text-xs text-muted-foreground">
                  {diagnostic.findingSummary}
                  {check.config_version ? ` · ${check.config_version}` : ""}
                  {check.last_checked_at
                    ? copy("admin:auto.reviewCheckMatrixPanel.lastReadValue", { value1: formatDateTime(check.last_checked_at, currentLocale()) })
                    : check.completed_at
                      ? copy("admin:auto.reviewCheckMatrixPanel.completeValue", { value1: formatDateTime(check.completed_at, currentLocale()) })
                      : ""}
                </div>
                <div className="mt-2 rounded-md border border-slate-500/20 bg-slate-500/5 p-2 text-sm">
                  <div className="font-medium">{diagnostic.reviewTitle}</div>
                  <div className="mt-1 text-sm text-muted-foreground">{diagnostic.guidance}</div>
                  <div className="mt-1 text-xs font-medium">{diagnostic.nextActorLabel}</div>
                  <VerificationDiagnosticGuide
                    presentation={diagnostic}
                    className="mt-2"
                  />
                  {check.details_url && (
                    <a
                      href={check.details_url}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-2 inline-flex items-center gap-1 text-xs text-blue-300 hover:text-blue-200"
                    >
                      {copy("admin:auto.reviewCheckMatrixPanel.viewPluginRepositoryActionsRun")}
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
                {retry && !verificationDegraded && (
                  <div className={`mt-2 text-xs font-medium ${
                    check.execution_state === "idle" && check.conclusion === "error"
                      ? "text-red-300"
                      : "text-blue-200"
                  }`}>
                    {retry}
                  </div>
                )}
                {check.failure_message && (
                  <details className="mt-2 text-xs text-muted-foreground">
                    <summary className="cursor-pointer">{copy("admin:auto.reviewCheckMatrixPanel.internalDiagnosticDetails")}</summary>
                    <div className="mt-1 break-all text-red-300">{check.failure_message}</div>
                  </details>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className={execution.className}>
                  {copy("admin:auto.reviewCheckMatrixPanel.implement")}{execution.label}
                </Badge>
                <Badge variant="outline" className={conclusion.className}>
                  {copy("admin:auto.reviewCheckMatrixPanel.inConclusion")}{conclusion.label}
                </Badge>
              </div>
              {action && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={pending || action.disabled}
                  onClick={() => onRun(check.check_id)}
                >
                  {pending ? (
                    <LoaderCircle className="mr-2 h-4 w-4 animate-spin" />
                  ) : check.conclusion == null ? (
                    <Play className="mr-2 h-4 w-4" />
                  ) : (
                    <RotateCcw className="mr-2 h-4 w-4" />
                  )}
                  {pending ? copy("admin:auto.reviewCheckMatrixPanel.joiningTheQueue") : action.label}
                </Button>
              )}
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}
