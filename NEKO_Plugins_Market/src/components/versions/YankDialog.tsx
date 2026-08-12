import { copy } from "../../i18n/index.js";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { getVersionErrorMessage, versionsApi } from "@/services/versions";
import type { PluginVersion } from "@/services/types";
import { reportError } from "@/lib/error-reporting";

interface YankDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pluginId: number;
  version: PluginVersion;
  /** 当前操作者是 admin 但不是作者时，文案改为"管理员撤回" */
  adminAction: boolean;
  onSuccess: () => void;
}

export function YankDialog({
  open,
  onOpenChange,
  pluginId,
  version,
  adminAction,
  onSuccess,
}: YankDialogProps) {
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = reason.trim();
    if (trimmed.length < 1 || trimmed.length > 500) {
      toast.error(copy("submission:auto.yankDialog.retractionReasonMustBe1500Characters"));
      return;
    }
    setSubmitting(true);
    try {
      const resp = await versionsApi.yank(pluginId, version.id, { reason: trimmed });
      toast.success(copy("submission:auto.yankDialog.withdrawnVValue", { value1: resp.yanked.version }));
      if (resp.promoted) {
        toast.info(copy("submission:auto.yankDialog.automaticallyPromotedVValueToTheLatestVersion", { value1: resp.promoted.version, value2: resp.promoted.channel }));
      }
      setReason("");
      onSuccess();
    } catch (err) {
      const message = getVersionErrorMessage(err, copy("submission:auto.yankDialog.undoFailed"));
      toast.error(message);
      reportError(err, {
        title: copy("submission:auto.yankDialog.failedToWithdrawVersion"),
        severity: "warn",
        context: {
          module: "yankDialog",
          action: "submit",
          pluginId,
          versionId: version.id,
        },
      });
    } finally {
      setSubmitting(false);
    }
  }

  const title = adminAction
    ? copy("submission:auto.yankDialog.adminWithdrawVValue", { value1: version.version })
    : copy("submission:auto.yankDialog.withdrawVValue", { value1: version.version });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="bg-[#1A1A2E] border-slate-800 text-slate-200">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="text-slate-400">
            {copy("submission:auto.yankDialog.withdrawalIsAOneWayOperationAndCannot")}
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={onSubmit}>
          <div className="space-y-1.5">
            <Label htmlFor="yank_reason">{copy("submission:auto.yankDialog.reasonForWithdrawal1500Words")}</Label>
            <Textarea
              id="yank_reason"
              required
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={500}
              placeholder={copy("submission:auto.yankDialog.forExampleSeriousSecurityVulnerabilitiesAreDiscoveredPackage")}
              className="bg-[#0F0F1A] border-slate-700 text-slate-200 min-h-[100px]"
            />
            <p className="text-xs text-slate-500">{reason.trim().length} / 500</p>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
              className="border-slate-700 text-slate-300 hover:bg-slate-800"
            >
              {copy("submission:auto.publishFromReleaseDialog.cancel")}
            </Button>
            <Button
              type="submit"
              disabled={submitting}
              className="bg-red-500 text-white hover:bg-red-500/90"
            >
              {submitting ? copy("submission:auto.yankDialog.withdrawing") : copy("submission:auto.submissionDetailWorkspace.confirmWithdrawal")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
