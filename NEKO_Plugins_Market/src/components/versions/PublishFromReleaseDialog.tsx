import { copy } from "../../i18n/index.js";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { getVersionErrorMessage, versionsApi } from "@/services/versions";
import { reportError } from "@/lib/error-reporting";
import {
  availablePackageReleases,
  presentReleaseCandidate,
  selectDefaultReleaseCandidate,
} from "@/lib/release-candidate-presentation";
import type { VersionReleaseCandidate } from "@/services/types";

const RELEASE_URL_PATTERN =
  /^https?:\/\/github\.com\/[^/]+\/[^/]+\/releases\/(?:tag\/[^/?#]+|\d+)\/?$/i;

interface PublishFromReleaseDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pluginId: number;
  onSuccess: () => void;
}

export function PublishFromReleaseDialog({
  open,
  onOpenChange,
  pluginId,
  onSuccess,
}: PublishFromReleaseDialogProps) {
  const [releaseUrl, setReleaseUrl] = useState("");
  const [channel, setChannel] = useState<"stable" | "beta">("stable");
  const [changelog, setChangelog] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [candidates, setCandidates] = useState<VersionReleaseCandidate[]>([]);
  const [candidateError, setCandidateError] = useState("");
  const [validationError, setValidationError] = useState("");

  const packageCandidates = candidates.filter((item) => item.has_package_asset);
  const availableCandidates = availablePackageReleases(candidates);
  const unavailableCandidates = packageCandidates.filter(
    (item) => item.publication_state !== "available",
  );

  function reset() {
    setReleaseUrl("");
    setChannel("stable");
    setChangelog("");
    setSubmitting(false);
    setLoadingCandidates(false);
    setCandidates([]);
    setCandidateError("");
    setValidationError("");
  }

  const loadReleaseCandidates = useCallback(async () => {
    setLoadingCandidates(true);
    setCandidateError("");
    try {
      const items = await versionsApi.releaseCandidates(pluginId);
      setCandidates(items);
      const firstPackageRelease = selectDefaultReleaseCandidate(items);
      if (firstPackageRelease) {
        setReleaseUrl(firstPackageRelease.release_url);
        if (firstPackageRelease.prerelease) {
          setChannel("beta");
        }
      } else if (items.some((item) => item.has_package_asset)) {
        setReleaseUrl("");
        setCandidateError(
          copy("submission:auto.publishFromReleaseDialog.releasesContainingPlugInPackageAssetsHaveBeen"),
        );
      } else if (items.length > 0) {
        setCandidateError(copy("submission:auto.publishFromReleaseDialog.githubReleaseFoundButNoAssetsContainingNeko"));
      } else {
        setCandidateError(copy("submission:auto.publishFromReleaseDialog.githubReleaseNotFoundPleasePushVTags"));
      }
    } catch (err) {
      const message = getVersionErrorMessage(err, copy("submission:auto.publishFromReleaseDialog.failedToAutomaticallyObtainGithubRelease"));
      setCandidateError(message);
      reportError(err, {
        title: copy("submission:auto.publishFromReleaseDialog.failedToAutomaticallyObtainGithubRelease"),
        severity: "warn",
        context: {
          module: "publishFromRelease",
          action: "releaseCandidates",
          pluginId,
        },
      });
    } finally {
      setLoadingCandidates(false);
    }
  }, [pluginId]);

  useEffect(() => {
    if (open) {
      void loadReleaseCandidates();
    }
  }, [open, loadReleaseCandidates]);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!RELEASE_URL_PATTERN.test(releaseUrl.trim())) {
      setValidationError(
        copy("submission:auto.publishFromReleaseDialog.releaseUrlMustBeHttpsGithubComOwner"),
      );
      return;
    }
    setValidationError("");
    setSubmitting(true);
    try {
      const created = await versionsApi.publishFromRelease(pluginId, {
        release_url: releaseUrl.trim(),
        channel,
        changelog: changelog.trim() || undefined,
      });
      if (created.verification_status === "unverified") {
        toast.warning(copy("submission:auto.publishFromReleaseDialog.publishedVValueNotAutomaticallyVerified", { value1: created.version }));
      } else {
        toast.success(copy("submission:auto.publishFromReleaseDialog.publishedVValueValue", { value1: created.version, value2: created.channel }));
      }
      reset();
      onSuccess();
    } catch (err) {
      const message = getVersionErrorMessage(err, copy("submission:auto.publishFromReleaseDialog.publishingFailed"));
      reportError(err, {
        title: copy("submission:auto.publishFromReleaseDialog.releaseVersionFailed"),
        userMessage: message,
        severity: "warn",
        context: {
          module: "publishFromRelease",
          action: "submit",
          pluginId,
          channel,
        },
      });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !submitting) reset();
        onOpenChange(next);
      }}
    >
      <DialogContent className="bg-[#1A1A2E] border-slate-800 text-slate-200">
        <DialogHeader>
          <DialogTitle>{copy("submission:auto.publishFromReleaseDialog.releaseNewVersion")}</DialogTitle>
          <DialogDescription className="text-slate-400">
            {copy("submission:auto.publishFromReleaseDialog.marketOnlyReadsGithubReleaseMetadataAndAsset")}
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={onSubmit}>
          <div className="space-y-1.5">
            <Label htmlFor="release_url">GitHub Release URL</Label>
            <div className="flex flex-col gap-2 sm:flex-row">
              <Select
                value={availableCandidates.find((item) => item.release_url === releaseUrl)?.release_url ?? ""}
                onValueChange={(value) => {
                  const selected = candidates.find((item) => item.release_url === value);
                  setReleaseUrl(value);
                  if (selected?.prerelease) {
                    setChannel("beta");
                  }
                }}
                disabled={loadingCandidates || packageCandidates.length === 0}
              >
                <SelectTrigger className="bg-[#0F0F1A] border-slate-700 text-slate-200 sm:w-[220px]">
                  <SelectValue
                    placeholder={loadingCandidates ? copy("submission:auto.publishFromReleaseDialog.gettingRelease") : copy("submission:auto.publishFromReleaseDialog.selectRelease")}
                  />
                </SelectTrigger>
                <SelectContent>
                  {packageCandidates.map((item) => {
                    const presentation = presentReleaseCandidate(item);
                    return (
                      <SelectItem
                        key={item.release_url}
                        value={item.release_url}
                        disabled={presentation.disabled}
                      >
                        {presentation.label}
                      </SelectItem>
                    );
                  })}
                </SelectContent>
              </Select>
              <Button
                type="button"
                variant="outline"
                onClick={() => loadReleaseCandidates()}
                disabled={loadingCandidates || submitting}
                className="border-slate-700 text-slate-300 hover:bg-slate-800"
              >
                {loadingCandidates ? copy("submission:auto.publishFromReleaseDialog.getting") : copy("submission:auto.publishFromReleaseDialog.reacquire")}
              </Button>
            </div>
            <Input
              id="release_url"
              type="url"
              required
              placeholder="https://github.com/your/plugin/releases/tag/v1.2.0"
              value={releaseUrl}
              onChange={(e) => setReleaseUrl(e.target.value)}
              className="bg-[#0F0F1A] border-slate-700 text-slate-200"
            />
            {candidateError && (
              <p className="text-xs text-amber-300">{candidateError}</p>
            )}
            {availableCandidates.length > 0 && !candidateError && (
              <p className="text-xs text-slate-500">
                {copy("submission:auto.publishFromReleaseDialog.readAutomatically")} {availableCandidates.length} {copy("submission:auto.publishFromReleaseDialog.aGithubReleaseThatIsReadyForRelease")}
              </p>
            )}
            {unavailableCandidates.map((item) => {
              const presentation = presentReleaseCandidate(item);
              return (
                <p key={item.release_url} className="text-xs text-slate-500">
                  {presentation.label}：{presentation.guidance}
                </p>
              );
            })}
            {validationError && (
              <p className="text-xs text-red-400">{validationError}</p>
            )}
          </div>

          <div className="space-y-1.5">
            <Label>Channel</Label>
            <Select value={channel} onValueChange={(v) => setChannel(v as "stable" | "beta")}>
              <SelectTrigger className="bg-[#0F0F1A] border-slate-700 text-slate-200">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="stable">{copy("submission:auto.publishFromReleaseDialog.stableOfficialVersionDefault")}</SelectItem>
                <SelectItem value="beta">{copy("submission:auto.publishFromReleaseDialog.beta")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="changelog">{copy("submission:auto.publishFromReleaseDialog.changelogOptionalSupportsMarkdown")}</Label>
            <Textarea
              id="changelog"
              value={changelog}
              onChange={(e) => setChangelog(e.target.value)}
              placeholder={copy("submission:auto.publishFromReleaseDialog.thisUpdateContains")}
              className="bg-[#0F0F1A] border-slate-700 text-slate-200 min-h-[100px]"
            />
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
              className="bg-primary text-primary-foreground hover:bg-primary/90"
            >
              {submitting ? copy("submission:auto.publishFromReleaseDialog.pullingAndPublishing") : copy("submission:auto.submissionDetailWorkspace.release")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
