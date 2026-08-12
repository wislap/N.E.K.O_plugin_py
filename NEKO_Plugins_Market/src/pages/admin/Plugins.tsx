import { copy, currentLocale } from "../../i18n/index.js";
import { formatDate as formatLocalizedDate } from "../../i18n/format.js";
import { useCallback, useEffect, useState } from "react";
import {
  Calendar,
  ChevronLeft,
  ChevronRight,
  Download,
  ThumbsUp,
  ExternalLink,
  MoreHorizontal,
  Package,
  RefreshCcw,
  Search,
  Star,
  Trash2,
  User
} from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from "@/components/ui/table";
import { adminApi, type Plugin } from "@/services/adminApi";
import { notifySuccess, reportError } from "@/lib/error-reporting";

type StatusFilter = "all" | "approved" | "disabled";
type FeaturedFilter = "all" | "featured";
type SortValue = "created_at:desc" | "created_at:asc" | "download_count:desc" | "likes:desc" | "name:asc";

const statusLabels: Record<string, string> = {
  approved: copy("admin:auto.plugins.published"),
  disabled: copy("admin:auto.plugins.disabled")
};

function formatDate(value?: string | null) {
  if (!value) return "-";
  return formatLocalizedDate(value, currentLocale());
}

function statusBadge(plugin: Plugin) {
  if (plugin.status === "approved") {
    return <Badge variant="outline" className="border-green-500/20 bg-green-500/10 text-green-600">{copy("admin:auto.plugins.published")}</Badge>;
  }
  if (plugin.status === "disabled") {
    return <Badge variant="outline" className="border-red-500/20 bg-red-500/10 text-red-600">{copy("admin:auto.plugins.disabled")}</Badge>;
  }
  return <Badge variant="outline">{statusLabels[plugin.status] ?? plugin.status}</Badge>;
}

export default function AdminPlugins() {
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [featured, setFeatured] = useState<FeaturedFilter>("all");
  const [sort, setSort] = useState<SortValue>("created_at:desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [selectedPlugin, setSelectedPlugin] = useState<Plugin | null>(null);
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchQuery.trim());
      setPage(1);
    }, 300);

    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const fetchPlugins = useCallback(async () => {
    const [sortBy, sortOrder] = sort.split(":") as [SortValue extends `${infer Field}:${string}` ? Field : string, "asc" | "desc"];
    try {
      setIsLoading(true);
      const data = await adminApi.getAdminPlugins({
        q: debouncedSearch || undefined,
        status: status === "all" ? undefined : status,
        featured_only: featured === "featured" ? true : undefined,
        sort_by: sortBy as "created_at" | "download_count" | "likes" | "name",
        sort_order: sortOrder,
        page,
        page_size: pageSize
      });
      setPlugins(data.items);
      setTotal(data.total);
      setTotalPages(data.total_pages ?? 0);
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.plugins.failedToGetPluginList"),
        userMessage: copy("admin:auto.plugins.unableToLoadPluginListPleaseTryAgain"),
        context: { module: "admin.plugins", action: "fetchPlugins", debouncedSearch, status, featured, sort, page, pageSize }
      });
      setPlugins([]);
      setTotal(0);
      setTotalPages(0);
    } finally {
      setIsLoading(false);
    }
  }, [debouncedSearch, featured, page, pageSize, sort, status]);

  useEffect(() => {
    void fetchPlugins();
  }, [fetchPlugins]);

  const openDelete = (plugin: Plugin) => {
    setSelectedPlugin(plugin);
    setIsDeleteOpen(true);
  };

  const handleDelete = async () => {
    if (!selectedPlugin) return;
    try {
      setIsDeleting(true);
      await adminApi.deleteAdminPlugin(selectedPlugin.id);
      notifySuccess(copy("admin:auto.plugins.pluginDeleted"));
      setIsDeleteOpen(false);
      await fetchPlugins();
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.plugins.failedToDeletePlugin"),
        userMessage: copy("admin:auto.plugins.failedToDeleteThePlugInPleaseCheck"),
        context: { module: "admin.plugins", action: "deletePlugin", pluginId: selectedPlugin.id }
      });
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.plugInManagement")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.plugins.viewAndRemoveMarketPlugins")}</p>
        </div>
        <Button variant="outline" onClick={() => void fetchPlugins()} disabled={isLoading}>
          <RefreshCcw className="mr-2 h-4 w-4" />
          {copy("admin:auto.logs.refresh")}
        </Button>
      </div>

      <Card>
        <CardHeader className="space-y-3 pb-3">
          <div className="relative">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder={copy("admin:auto.plugins.searchPluginNameDescription")}
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="pl-10"
            />
          </div>
          <div className="grid gap-3 md:grid-cols-4">
            <Select
              value={status}
              onValueChange={(value: StatusFilter) => {
                setStatus(value);
                setPage(1);
              }}
            >
              <SelectTrigger>
                <SelectValue placeholder={copy("admin:auto.plugins.pluginStatus")} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{copy("admin:auto.plugins.allStatus")}</SelectItem>
                <SelectItem value="approved">{copy("admin:auto.plugins.published")}</SelectItem>
                <SelectItem value="disabled">{copy("admin:auto.plugins.disabled")}</SelectItem>
              </SelectContent>
            </Select>

            <Select
              value={featured}
              onValueChange={(value: FeaturedFilter) => {
                setFeatured(value);
                setPage(1);
              }}
            >
              <SelectTrigger>
                <SelectValue placeholder={copy("admin:auto.plugins.recommendedStatus")} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">{copy("admin:auto.plugins.allPlugins")}</SelectItem>
                <SelectItem value="featured">{copy("admin:auto.plugins.recommendedOnly")}</SelectItem>
              </SelectContent>
            </Select>

            <Select
              value={sort}
              onValueChange={(value: SortValue) => {
                setSort(value);
                setPage(1);
              }}
            >
              <SelectTrigger>
                <SelectValue placeholder={copy("admin:auto.categories.sort")} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="created_at:desc">{copy("admin:auto.plugins.latestCreation")}</SelectItem>
                <SelectItem value="created_at:asc">{copy("admin:auto.plugins.oldestCreated")}</SelectItem>
                <SelectItem value="download_count:desc">{copy("admin:auto.plugins.mostDownloaded")}</SelectItem>
                <SelectItem value="likes:desc">{copy("admin:auto.plugins.mostLiked")}</SelectItem>
                <SelectItem value="name:asc">{copy("admin:auto.plugins.nameAZ")}</SelectItem>
              </SelectContent>
            </Select>

            <Select
              value={String(pageSize)}
              onValueChange={(value) => {
                setPageSize(Number(value));
                setPage(1);
              }}
            >
              <SelectTrigger>
                <SelectValue placeholder={copy("admin:auto.plugins.quantityPerPage")} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="10">{copy("admin:auto.plugins.10PerPage")}</SelectItem>
                <SelectItem value="20">{copy("admin:auto.plugins.20PerPage")}</SelectItem>
                <SelectItem value="50">{copy("admin:auto.plugins.50PerPage")}</SelectItem>
                <SelectItem value="100">{copy("admin:auto.plugins.100PerPage")}</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </CardHeader>
        <CardContent>
          <div className="mb-4 text-sm text-muted-foreground">
            {copy("admin:auto.plugins.common")} {total} {copy("admin:auto.plugins.plugIns")}
            {debouncedSearch && <span>{copy("admin:auto.plugins.searchingFor")}{debouncedSearch}”</span>}
          </div>

          {isLoading ? (
            <div className="py-8 text-center text-muted-foreground">{copy("admin:auto.categories.loading")}</div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{copy("admin:auto.plugins.plugIn")}</TableHead>
                  <TableHead>{copy("admin:auto.plugins.author")}</TableHead>
                  <TableHead>{copy("admin:auto.plugins.state")}</TableHead>
                  <TableHead>{copy("admin:auto.plugins.version")}</TableHead>
                  <TableHead>{copy("admin:auto.plugins.data")}</TableHead>
                  <TableHead>{copy("admin:auto.plugins.creationTime")}</TableHead>
                  <TableHead className="text-right">{copy("admin:auto.categories.operate")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {plugins.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="py-8 text-center text-muted-foreground">
                      {copy("admin:auto.plugins.noPlugInDataYet")}
                    </TableCell>
                  </TableRow>
                ) : (
                  plugins.map((plugin) => (
                    <TableRow key={plugin.id}>
                      <TableCell>
                        <div className="flex min-w-0 items-center gap-3">
                          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-primary/10">
                            <Package className="h-4 w-4 text-primary" />
                          </div>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-medium">{plugin.name}</span>
                              {plugin.is_featured > 0 && (
                                <Badge variant="outline" className="border-amber-500/20 bg-amber-500/10 text-amber-600">
                                  <Star className="mr-1 h-3 w-3" />
                                  {copy("admin:auto.plugins.recommend")}
                                </Badge>
                              )}
                            </div>
                            <div className="mt-1 max-w-[320px] truncate font-mono text-xs text-muted-foreground">
                              {plugin.slug}
                            </div>
                          </div>
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-1 text-sm text-muted-foreground">
                          <User className="h-3.5 w-3.5" />
                          {plugin.author_name}
                        </div>
                      </TableCell>
                      <TableCell>{statusBadge(plugin)}</TableCell>
                      <TableCell>
                        {plugin.latest_version ? (
                          <div className="space-y-1 text-sm">
                            <div className="font-mono">{plugin.latest_version.version}</div>
                            <Badge variant="outline">{plugin.latest_version.channel}</Badge>
                          </div>
                        ) : (
                          <span className="text-sm text-muted-foreground">{copy("admin:auto.plugins.noVersionAvailable")}</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <div className="space-y-1 text-sm text-muted-foreground">
                          <div className="flex items-center gap-1">
                            <Download className="h-3.5 w-3.5" />
                            {plugin.download_count}
                          </div>
                          <div className="flex items-center gap-1">
                            <ThumbsUp className="h-3.5 w-3.5" />
                            {plugin.likes}
                          </div>
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-1 text-sm text-muted-foreground">
                          <Calendar className="h-3.5 w-3.5" />
                          {formatDate(plugin.created_at)}
                        </div>
                      </TableCell>
                      <TableCell className="text-right">
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button variant="ghost" size="icon">
                              <MoreHorizontal className="h-4 w-4" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            {plugin.status === "approved" && (
                              <DropdownMenuItem asChild>
                                <Link to={`/plugin/${plugin.id}`}>
                                  <ExternalLink className="mr-2 h-4 w-4" />
                                  {copy("admin:auto.plugins.checkTheDetails")}
                                </Link>
                              </DropdownMenuItem>
                            )}
                            <DropdownMenuItem className="text-red-500" onClick={() => openDelete(plugin)}>
                              <Trash2 className="mr-2 h-4 w-4" />
                              {copy("admin:auto.categories.delete")}
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          )}

          {!isLoading && totalPages > 1 && (
            <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="text-sm text-muted-foreground">
                {copy("admin:auto.plugins.no")} {page} / {totalPages} {copy("admin:auto.plugins.page")}
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage((current) => Math.max(1, current - 1))}
                  disabled={page <= 1}
                >
                  <ChevronLeft className="mr-1 h-4 w-4" />
                  {copy("admin:auto.plugins.previousPage")}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
                  disabled={page >= totalPages}
                >
                  {copy("admin:auto.plugins.nextPage")}
                  <ChevronRight className="ml-1 h-4 w-4" />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={isDeleteOpen} onOpenChange={setIsDeleteOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.plugins.confirmPluginRemoval")}</DialogTitle>
            <DialogDescription>
              {copy("admin:auto.plugins.areYouSureYouWantToDeleteThe")}{selectedPlugin?.name}{copy("admin:auto.plugins.thisOperationWillDeletePlugInAssociatedData")}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsDeleteOpen(false)} disabled={isDeleting}>
              {copy("admin:auto.reviewApprovalGatePanel.cancel")}
            </Button>
            <Button variant="destructive" onClick={handleDelete} disabled={isDeleting}>
              {isDeleting ? copy("admin:auto.plugins.deleting") : copy("admin:auto.categories.delete")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
