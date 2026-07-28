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
            新增 {check.new_findings.length}
          </Badge>
          <Badge variant="outline" className="border-amber-500/30 text-amber-300">
            仍存在 {check.persistent_findings.length}
          </Badge>
          <Badge variant="outline" className="border-emerald-500/30 text-emerald-300">
            已解决 {check.resolved_findings.length}
          </Badge>
        </div>
      </div>
      {check.config_changed && (
        <p className="text-xs text-amber-300">
          两次检查使用的规则版本不同，变化数量可能包含规则升级带来的差异。
        </p>
      )}
      <details open={check.new_findings.length > 0}>
        <summary className="cursor-pointer text-sm font-medium text-red-300">
          新增问题（{check.new_findings.length}）
        </summary>
        <div className="mt-2">
          <FindingList findings={check.new_findings} emptyLabel="本次没有新增问题。" />
        </div>
      </details>
      <details open={check.persistent_findings.length > 0}>
        <summary className="cursor-pointer text-sm font-medium text-amber-300">
          仍存在（{check.persistent_findings.length}）
        </summary>
        <div className="mt-2">
          <FindingList findings={check.persistent_findings} emptyLabel="旧问题已经全部解决。" />
        </div>
      </details>
      <details>
        <summary className="cursor-pointer text-sm font-medium text-emerald-300">
          已解决（{check.resolved_findings.length}）
        </summary>
        <div className="mt-2">
          <FindingList findings={check.resolved_findings} emptyLabel="暂无已解决问题。" />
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
    return <div className="rounded-lg border p-4 text-sm text-muted-foreground">正在比较 Revision…</div>;
  }
  if (isError) {
    return (
      <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
        Revision 检查结果比较加载失败。
      </div>
    );
  }
  if (!diff || diff.checks.length === 0) return null;
  return (
    <section className="space-y-3 rounded-xl border border-blue-500/20 bg-blue-500/5 p-4">
      <div>
        <h3 className="flex items-center gap-2 font-semibold">
          <GitCompareArrows className="h-4 w-4 text-blue-300" />
          Revision 检查变化
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Revision {diff.current_revision_number}
          {diff.previous_revision_number
            ? ` 对比 Revision ${diff.previous_revision_number}`
            : " · 首次检查"}
        </p>
      </div>
      {diff.checks.map((check) => {
        if (check.comparison === "comparable") {
          return <ComparableCheck key={check.check_id} check={check} />;
        }
        const currentUnavailable = check.comparison === "current_unavailable";
        const message = check.comparison === "first_revision"
          ? "这是首次检查，当前问题没有上一版可供比较。"
          : currentUnavailable
            ? "当前检查尚未成功完成，不能判断旧问题是否已解决。"
            : "上一 Revision 没有可比较的有效报告，当前问题不会被误标为新增。";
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
                  查看当前问题（{check.current_findings.length}）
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
