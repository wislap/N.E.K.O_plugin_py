import { useMemo, useState } from "react";
import { Archive, CheckCircle2, CircleSlash, ExternalLink } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { REVIEW_ARCHIVE_LIST_PARAMS, useReviewSubmissions } from "@/admin/reviewQueries";
import {
  resolvedReviewTerminalKind,
  reviewTerminalPresentation,
  type ReviewTerminalKind,
} from "@/admin/reviewArchivePresentation";
import { reviewPaginationPresentation } from "@/admin/reviewPaginationPresentation";

function terminalBadgeClass(tone: ReturnType<typeof reviewTerminalPresentation>["tone"]) {
  if (tone === "success") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (tone === "danger") return "border-red-500/30 bg-red-500/10 text-red-300";
  if (tone === "warning") return "border-orange-500/30 bg-orange-500/10 text-orange-300";
  return "border-slate-500/30 bg-slate-500/10 text-slate-300";
}

type ArchiveFilter = "all" | ReviewTerminalKind;

export default function ReviewArchive() {
  const [page, setPage] = useState(1);
  const [filter, setFilter] = useState<ArchiveFilter>("all");
  const listParams = useMemo(() => (
    page === 1 && filter === "all"
      ? REVIEW_ARCHIVE_LIST_PARAMS
      : {
          ...REVIEW_ARCHIVE_LIST_PARAMS,
          terminal_kind: filter === "all" ? undefined : filter,
          page,
        }
  ), [filter, page]);
  const { data, isLoading, isFetching } = useReviewSubmissions(listParams);
  const items = useMemo(() => data?.items ?? [], [data?.items]);
  const terminalCounts = data?.facets;
  const allArchivedCount = terminalCounts
    ? terminalCounts.approved
      + terminalCounts.rejected
      + terminalCounts.author_withdrawn
      + terminalCounts.reviewer_closed
      + terminalCounts.superseded
      + terminalCounts.unknown
    : 0;
  const visibleItems = useMemo(() => items.filter((item) => (
    filter === "all" || resolvedReviewTerminalKind(item.terminal_kind, item.decision) === filter
  )), [filter, items]);
  const pagination = reviewPaginationPresentation(data, {
    fallbackPage: page,
    fallbackTotal: visibleItems.length,
    itemLabel: filter === "all" ? "条归档" : "条当前分类归档",
    facetLabel: "分类数量为全部归档统计",
  });

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold">审核归档</h2>
        <p className="text-muted-foreground">
          保留所有关闭后的审核申请，方便误操作恢复和后续追溯。
          {isFetching && !isLoading ? " 正在同步最新数据..." : ""}
        </p>
      </div>

      <div className="flex flex-wrap gap-2" aria-label="按归档结果筛选">
        {([
          ["all", "全部归档", allArchivedCount],
          ["approved", "已通过", terminalCounts?.approved ?? 0],
          ["rejected", "已拒绝", terminalCounts?.rejected ?? 0],
          ["author_withdrawn", "开发者撤回", terminalCounts?.author_withdrawn ?? 0],
          ["reviewer_closed", "审核员关闭", terminalCounts?.reviewer_closed ?? 0],
          ["superseded", "已替代", terminalCounts?.superseded ?? 0],
          ["unknown", "来源未知", terminalCounts?.unknown ?? 0],
        ] as const).map(([value, label, count]) => (
          <Button
            key={value}
            type="button"
            size="sm"
            variant={filter === value ? "secondary" : "outline"}
            aria-pressed={filter === value}
            onClick={() => {
              setFilter(value);
              setPage(1);
            }}
          >
            {label} · {count}
          </Button>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        {pagination.summary}
      </p>

      <div className="space-y-3">
        {isLoading && Array.from({ length: 4 }).map((_, index) => (
          <Card key={index}>
            <CardHeader>
              <Skeleton className="h-5 w-56" />
            </CardHeader>
            <CardContent>
              <Skeleton className="h-4 w-full max-w-xl" />
            </CardContent>
          </Card>
        ))}

        {!isLoading && visibleItems.length === 0 && (
          <Card>
            <CardContent className="flex items-center gap-3 py-8 text-muted-foreground">
              <Archive className="h-5 w-5" />
              {allArchivedCount === 0 ? "暂无已归档的审核申请" : "这个归档分类目前为空"}
            </CardContent>
          </Card>
        )}

        {!isLoading && visibleItems.map((item) => {
          const snapshot = item.current_snapshot;
          const terminal = reviewTerminalPresentation(item.terminal_kind, item.decision);
          const isApproved = resolvedReviewTerminalKind(item.terminal_kind, item.decision) === "approved";
          const Icon = isApproved ? CheckCircle2 : CircleSlash;
          return (
            <Card key={item.id}>
              <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0">
                <div className="min-w-0">
                  <CardTitle className="truncate text-base">
                    {snapshot?.plugin_name ?? `提交 #${item.id}`}
                  </CardTitle>
                  <p className="mt-1 truncate text-sm text-muted-foreground">
                    {snapshot?.repo_url ?? "未记录仓库地址"}
                  </p>
                </div>
                <Badge variant="outline" className={`gap-1 ${terminalBadgeClass(terminal.tone)}`}>
                  <Icon className="h-3.5 w-3.5" />
                  {terminal.label}
                </Badge>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
                <span>{terminal.description}</span>
                <span>未解决评论 {item.review_counts.unresolved}</span>
                <span>关闭时间 {item.closed_at ? new Date(item.closed_at).toLocaleString() : "-"}</span>
                {snapshot?.repo_url && (
                  <Button asChild variant="ghost" size="sm" className="ml-auto gap-2">
                    <a href={snapshot.repo_url} target="_blank" rel="noreferrer">
                      <ExternalLink className="h-4 w-4" />
                      GitHub
                    </a>
                  </Button>
                )}
              </CardContent>
            </Card>
          );
        })}
      </div>

      {pagination.hasMultiplePages && (
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={!data?.has_prev || isFetching}
            onClick={() => {
              setPage((current) => Math.max(1, current - 1));
            }}
          >
            上一页
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={!data?.has_next || isFetching}
            onClick={() => {
              setPage((current) => current + 1);
            }}
          >
            下一页
          </Button>
        </div>
      )}
    </div>
  );
}
