import { ShieldAlert } from "lucide-react";
import {
  reviewApprovalStatusClass,
  reviewApprovalStatusLabel
} from "@/admin/reviewApprovalPresentation";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { ReviewApprovalGate } from "@/services/adminApi";

export function ReviewApprovalGatePanel({
  gate,
  isLoading,
  isError
}: {
  gate?: ReviewApprovalGate;
  isLoading: boolean;
  isError: boolean;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center justify-between gap-3 text-base">
          <span className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4" />
            审核门禁
          </span>
          {gate && (
            <Badge variant="outline" className={reviewApprovalStatusClass(gate.status)}>
              {reviewApprovalStatusLabel(gate.status)}
            </Badge>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {isLoading && <Skeleton className="h-20 w-full" />}
        {isError && (
          <div className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-red-300">
            审核门禁读取失败。为避免误发布，当前不能通过。
          </div>
        )}
        {gate?.blockers.map((blocker) => (
          <div key={blocker.code} className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-red-200">
            {blocker.message}
            {blocker.overrideable && <span className="ml-2 text-xs">可填写理由后例外通过</span>}
          </div>
        ))}
        {gate?.warnings.map((warning) => (
          <div key={warning.code} className="rounded-md border border-orange-500/30 bg-orange-500/10 p-3 text-orange-200">
            {warning.message}
          </div>
        ))}
        {gate?.can_approve && gate.warnings.length === 0 && (
          <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 p-3 text-emerald-200">
            当前快照已通过确定性检查，且没有阻塞性的人工审核意见。
          </div>
        )}
      </CardContent>
    </Card>
  );
}
