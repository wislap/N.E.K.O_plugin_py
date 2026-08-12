import { copy, currentLocale } from "../../i18n/index.js";
import { formatDateTime } from "../../i18n/format.js";
import { useState } from "react";
import { ShieldAlert, ShieldOff } from "lucide-react";
import {
  canWaiveAutomatedCheckResult,
  reviewApprovalStatusClass,
  reviewApprovalStatusLabel
} from "@/admin/reviewApprovalPresentation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import type { ReviewApprovalGate } from "@/services/adminApi";

export function ReviewApprovalGatePanel({
  gate,
  isLoading,
  isError,
  isMutating,
  onWaive,
  onRevoke
}: {
  gate?: ReviewApprovalGate;
  isLoading: boolean;
  isError: boolean;
  isMutating: boolean;
  onWaive: (evidenceRunId: number, reason: string) => Promise<boolean>;
  onRevoke: (evidenceRunId: number) => Promise<boolean>;
}) {
  const [dialogOpen, setDialogOpen] = useState(false);
  const [reason, setReason] = useState("");
  const automatedCheck = gate?.automated_check;
  const waiver = automatedCheck?.waiver;
  const canWaive = automatedCheck ? canWaiveAutomatedCheckResult(automatedCheck) : false;
  const verificationDegraded = gate?.warnings.some((warning) => (
    warning.code.startsWith("verification_degraded:")
  )) ?? false;

  const submitWaiver = async () => {
    if (!automatedCheck?.evidence_run_id) return;
    const saved = await onWaive(automatedCheck.evidence_run_id, reason.trim());
    if (saved) {
      setDialogOpen(false);
      setReason("");
    }
  };

  return (
    <>
      <Card>
      <CardHeader>
        <CardTitle className="flex items-center justify-between gap-3 text-base">
          <span className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4" />
            {copy("admin:auto.reviewApprovalGatePanel.auditAccessControl")}
          </span>
          {gate && (
            <Badge variant="outline" className={reviewApprovalStatusClass(gate.status)}>
              {reviewApprovalStatusLabel(gate.status, verificationDegraded)}
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {isLoading && <Skeleton className="h-20 w-full" />}
        {isError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-red-300">
            {copy("admin:auto.reviewApprovalGatePanel.failedToReadTheAuditAccessControlTo")}
          </div>
        )}
        {gate?.blockers.map((blocker) => (
          <div key={blocker.code} className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-red-200">
            {blocker.message}
            {blocker.overrideable && <span className="ml-2 text-xs">{copy("admin:auto.reviewApprovalGatePanel.exceptionsCanBePassedAfterFillingInThe")}</span>}
          </div>
        ))}
        {gate?.warnings.map((warning) => (
          <div key={warning.code} className="rounded-md border border-orange-500/30 bg-orange-500/10 p-3 text-orange-200">
            {warning.message}
          </div>
        ))}
        {waiver && (
          <div className="space-y-2 rounded-md border border-orange-500/30 bg-orange-500/10 p-3 text-orange-100">
            <div className="font-medium">{copy("admin:auto.reviewApprovalGatePanel.theResultOfThisAutomaticCheckHasBeen")}</div>
            <div className="text-xs text-orange-200/80">
              {copy("admin:auto.reviewApprovalGatePanel.auditor")}{waiver.actor_id} · {formatDateTime(waiver.created_at, currentLocale())}
            </div>
            <div className="whitespace-pre-wrap text-sm">{waiver.reason}</div>
            <Button
              size="sm"
              variant="outline"
              disabled={isMutating || !automatedCheck?.evidence_run_id}
              onClick={() => {
                if (automatedCheck?.evidence_run_id) {
                  void onRevoke(automatedCheck.evidence_run_id);
                }
              }}
            >
              {copy("admin:auto.reviewApprovalGatePanel.withdrawExemption")}
            </Button>
          </div>
        )}
        {canWaive && (
          <Button
            type="button"
            variant="outline"
            disabled={isMutating}
            onClick={() => setDialogOpen(true)}
          >
            <ShieldOff className="mr-2 h-4 w-4" />
            {copy("admin:auto.reviewApprovalGatePanel.exemptFromTheResultsOfThisAutomaticCheck")}
          </Button>
        )}
        {gate?.can_approve && gate.warnings.length === 0 && (
          <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 p-3 text-emerald-200">
            {copy("admin:auto.reviewApprovalGatePanel.githubActionsValidationForTheCurrentSnapshotPassed")}
          </div>
        )}
        </CardContent>
      </Card>

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.reviewApprovalGatePanel.exemptFromTheResultsOfThisAutomaticCheck")}</DialogTitle>
            <DialogDescription>
              {copy("admin:auto.reviewApprovalGatePanel.inspectionFindingsContinueToBeRetainedAndDisplayed")}
            </DialogDescription>
          </DialogHeader>
          <Textarea
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder={copy("admin:auto.reviewApprovalGatePanel.describeWhyTheseFindingsDoNotBlockThis")}
            rows={5}
            maxLength={2000}
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialogOpen(false)} disabled={isMutating}>
              {copy("admin:auto.reviewApprovalGatePanel.cancel")}
            </Button>
            <Button
              onClick={() => void submitWaiver()}
              disabled={isMutating || reason.trim().length < 10}
            >
              {copy("admin:auto.reviewApprovalGatePanel.confirmAndDocumentExemptions")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
