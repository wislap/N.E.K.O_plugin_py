import { copy } from "../../i18n/index.js";
import { History } from "lucide-react";
import {
  formatReviewTimelineOccurredAt,
  presentReviewTimelineItem,
  type ReviewTimelineTone,
} from "@/lib/review-timeline-presentation";
import type { ReviewTimelineItem } from "@/services/reviewTimeline";

function toneClass(tone: ReviewTimelineTone) {
  if (tone === "success") return "border-emerald-500 bg-emerald-500";
  if (tone === "warning") return "border-amber-500 bg-amber-500";
  if (tone === "danger") return "border-red-500 bg-red-500";
  if (tone === "info") return "border-blue-500 bg-blue-500";
  return "border-slate-500 bg-slate-500";
}

export function ReviewTimeline({
  items,
  isLoading = false,
  isError = false,
}: {
  items: ReviewTimelineItem[];
  isLoading?: boolean;
  isError?: boolean;
}) {
  return (
    <section className="rounded-xl border border-border bg-card p-4">
      <div className="mb-4">
        <h3 className="flex items-center gap-2 font-semibold">
          <History className="h-4 w-4" />
          {copy("review:auto.reviewTimeline.reviewTimeline")}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          {copy("review:auto.reviewTimeline.recordSubmissionWarehouseVerificationAndManualReviewAccording")}
        </p>
      </div>

      {isLoading && (
        <div className="rounded-lg border border-dashed p-5 text-center text-sm text-muted-foreground">
          {copy("review:auto.reviewTimeline.loadingAuditRecords")}
        </div>
      )}
      {!isLoading && isError && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-4 text-sm text-amber-700 dark:text-amber-300">
          {copy("review:auto.reviewTimeline.theTimelineTemporarilyFailsToLoadAndYou")}
        </div>
      )}
      {!isLoading && !isError && items.length === 0 && (
        <div className="rounded-lg border border-dashed p-5 text-center text-sm text-muted-foreground">
          {copy("review:auto.reviewTimeline.noReviewRecordYet")}
        </div>
      )}
      {!isLoading && !isError && items.length > 0 && (
        <>
        {items.length >= 200 && (
          <div className="mb-3 rounded-md border border-amber-500/20 bg-amber-500/5 p-2 text-xs text-amber-700 dark:text-amber-300">
            {copy("review:auto.reviewTimeline.theMostRecent200RecordsAreCurrentlyDisplayed")}
          </div>
        )}
        <ol className="space-y-0">
          {[...items].reverse().map((item, index) => {
            const presentation = presentReviewTimelineItem(item);
            const isLast = index === items.length - 1;
            return (
              <li key={item.id} className="relative flex gap-3 pb-5 last:pb-0">
                {!isLast && (
                  <span className="absolute bottom-0 left-[5px] top-3 w-px bg-border" aria-hidden="true" />
                )}
                <span
                  className={`relative mt-1 h-3 w-3 shrink-0 rounded-full border-2 shadow-[0_0_0_3px_hsl(var(--card))] ${toneClass(presentation.tone)}`}
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                    <div className="font-medium">{presentation.title}</div>
                    <time
                      dateTime={item.occurred_at}
                      title={item.occurred_at}
                      className="shrink-0 font-mono text-xs text-muted-foreground"
                    >
                      {formatReviewTimelineOccurredAt(item.occurred_at)}
                    </time>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
                    <span>{copy("review:auto.reviewTimeline.operator")}{presentation.actorLabel}</span>
                    {item.check_id && <span>{copy("review:auto.reviewTimeline.examine")}{item.check_id}</span>}
                  </div>
                  {presentation.description && (
                    <p className="mt-2 whitespace-pre-wrap text-sm text-muted-foreground">
                      {presentation.description}
                    </p>
                  )}
                  {presentation.nextActorLabel && (
                    <div className="mt-2 text-xs font-medium">{presentation.nextActorLabel}</div>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
        </>
      )}
    </section>
  );
}
