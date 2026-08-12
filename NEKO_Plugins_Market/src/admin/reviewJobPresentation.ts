import { copy } from "../i18n/index.js";
import type { ReviewJobStatus } from "./reviewJobStatus.js";

interface ReviewJobState {
  status: ReviewJobStatus;
  attempt_count: number;
}

export interface ReviewJobAction {
  label: string;
  disabled: boolean;
  statusLabel: string;
}

export function reviewJobAction(jobs: ReviewJobState[]): ReviewJobAction {
  const latest = jobs[0];
  if (!latest) {
    return { label: copy("admin:auto.reviewCheckPresentation.readVerificationStatus"), disabled: false, statusLabel: copy("admin:auto.reviewJobPresentation.notYetRunning") };
  }
  if (latest.status === "queued") {
    return { label: copy("admin:auto.reviewJobPresentation.alreadyQueued"), disabled: true, statusLabel: copy("admin:auto.reviewJobPresentation.waitingForWorkerToReceive") };
  }
  if (latest.status === "running") {
    return { label: copy("admin:auto.reviewJobPresentation.reviewIsRunning"), disabled: true, statusLabel: copy("admin:auto.reviewJobPresentation.executingAttemptValue", { value1: latest.attempt_count }) };
  }
  if (latest.status === "failed") {
    return { label: copy("admin:auto.reviewCheckPresentation.rereadVerificationStatus"), disabled: false, statusLabel: copy("admin:auto.reviewJobPresentation.executionFailed") };
  }
  return { label: copy("admin:auto.reviewCheckPresentation.rereadVerificationStatus"), disabled: false, statusLabel: copy("admin:auto.reviewJobPresentation.executionCompleted") };
}
