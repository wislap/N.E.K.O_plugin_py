import { copy } from "../../i18n/index.js";
import { Archive, CheckCircle2, ClipboardList, MessageSquareWarning, ShieldAlert, Timer } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ReviewWorkerOperationsPanel } from "@/components/admin/ReviewWorkerOperationsPanel";
import { useReviewOperations, useReviewOverview } from "@/admin/reviewQueries";

export default function ReviewOverview() {
  const overviewCards = [
    { key: "submitted", label: copy("admin:auto.reviewOverview.awaitingReview"), icon: ClipboardList },
    { key: "in_review", label: copy("admin:auto.reviewOverview.underReview"), icon: Timer },
    { key: "unresolved_critical", label: copy("admin:auto.reviewOverview.criticalUnresolved"), icon: ShieldAlert },
    { key: "unresolved_major", label: copy("admin:auto.reviewOverview.majorUnresolved"), icon: MessageSquareWarning },
    { key: "approved", label: copy("admin:auto.reviewArchivePresentation.passed"), icon: CheckCircle2 },
    { key: "closed", label: copy("admin:auto.reviewOverview.archived"), icon: Archive }
  ] as const;
  const { data: overview, isLoading, isFetching } = useReviewOverview();
  const operationsQuery = useReviewOperations();

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold">{copy("admin:auto.reviewOverview.reviewOverview")}</h2>
        <p className="text-muted-foreground">
          {copy("admin:auto.reviewOverview.viewThePluginReviewQueueRiskCommentsAnd")}
          {isFetching && !isLoading ? copy("admin:auto.reviewArchive.synchronizingLatestData") : ""}
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {overviewCards.map((item) => {
          const Icon = item.icon;
          return (
            <Card key={item.key}>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-sm font-medium text-muted-foreground">{item.label}</CardTitle>
                <Icon className="h-4 w-4 text-muted-foreground" />
              </CardHeader>
              <CardContent>
                {isLoading ? (
                  <Skeleton className="h-9 w-20" />
                ) : (
                  <div className="text-3xl font-bold">{overview?.[item.key] ?? 0}</div>
                )}
              </CardContent>
            </Card>
          );
        })}
      </div>

      <section className="space-y-3">
        <div>
          <h3 className="text-lg font-semibold">{copy("admin:auto.reviewOverview.auditInfrastructure")}</h3>
          <p className="text-sm text-muted-foreground">
            {copy("admin:auto.reviewOverview.viewWorkerTaskQueueAndPlatformExecutionExceptions")}
          </p>
        </div>
        <ReviewWorkerOperationsPanel
          operations={operationsQuery.data}
          isLoading={operationsQuery.isLoading}
          isError={operationsQuery.isError}
        />
      </section>
    </div>
  );
}
