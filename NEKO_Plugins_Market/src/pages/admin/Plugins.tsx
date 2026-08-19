import { copy, currentLocale } from "../../i18n/index.js";
import { formatDate as formatLocalizedDate } from "../../i18n/format.js";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Calendar,
  ChevronLeft,
  ChevronRight,
  Download,
  Pencil,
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
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { adminApi, type Plugin } from "@/services/adminApi";
import { notifySuccess, reportError } from "@/lib/error-reporting";
import { isGitHubRepositoryIconUrl } from "@/lib/github-repository-icon";

type StatusFilter = "all" | "approved" | "disabled";
type FeaturedFilter = "all" | "featured";
type SortValue = "created_at:desc" | "created_at:asc" | "download_count:desc" | "likes:desc" | "name:asc";

type PluginEditorForm = {
  name: string;
  short_description: string;
  description: string;
  icon_url: string;
  repo_url: string;
  zone_slug: string;
  tags: string;
  is_featured: boolean;
};

function splitTags(value: string) {
  return [...new Set(value.split(/[,，]/).map((tag) => tag.trim()).filter(Boolean))];
}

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
  return <Badge variant="outline">{plugin.status}</Badge>;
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
  const [editingPlugin, setEditingPlugin] = useState<Plugin | null>(null);
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [isEditorLoading, setIsEditorLoading] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const listRequestVersion = useRef(0);
  const editorRequestVersion = useRef(0);
  const [editorForm, setEditorForm] = useState<PluginEditorForm>({
    name: "",
    short_description: "",
    description: "",
    icon_url: "",
    repo_url: "",
    zone_slug: "",
    tags: "",
    is_featured: false
  });

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchQuery.trim());
      setPage(1);
    }, 300);

    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const fetchPlugins = useCallback(async () => {
    const requestVersion = ++listRequestVersion.current;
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
      if (requestVersion !== listRequestVersion.current) return;
      setPlugins(data.items);
      setTotal(data.total);
      setTotalPages(data.total_pages ?? 0);
    } catch (error) {
      if (requestVersion !== listRequestVersion.current) return;
      reportError(error, {
        title: copy("admin:auto.plugins.failedToGetPluginList"),
        userMessage: copy("admin:auto.plugins.unableToLoadPluginListPleaseTryAgain"),
        context: { module: "admin.plugins", action: "fetchPlugins", debouncedSearch, status, featured, sort, page, pageSize }
      });
      setPlugins([]);
      setTotal(0);
      setTotalPages(0);
    } finally {
      if (requestVersion === listRequestVersion.current) {
        setIsLoading(false);
      }
    }
  }, [debouncedSearch, featured, page, pageSize, sort, status]);

  useEffect(() => {
    void fetchPlugins();
  }, [fetchPlugins]);

  const openDelete = (plugin: Plugin) => {
    setSelectedPlugin(plugin);
    setIsDeleteOpen(true);
  };

  const openEditor = async (plugin: Plugin) => {
    const requestVersion = ++editorRequestVersion.current;
    setEditingPlugin(plugin);
    setIsEditorOpen(true);
    setIsEditorLoading(true);
    try {
      const detail = await adminApi.getAdminPlugin(plugin.id);
      if (requestVersion !== editorRequestVersion.current) return;
      setEditingPlugin(detail);
      setEditorForm({
        name: detail.name,
        short_description: detail.short_description ?? "",
        description: detail.description ?? "",
        icon_url: detail.icon_url ?? "",
        repo_url: detail.repo_url ?? "",
        zone_slug: detail.zone_slug ?? "",
        tags: (detail.tags ?? []).join(", "),
        is_featured: detail.is_featured > 0
      });
    } catch (error) {
      if (requestVersion !== editorRequestVersion.current) return;
      reportError(error, {
        title: copy("admin:auto.plugins.failedToLoadPluginInformation"),
        userMessage: copy("admin:auto.plugins.unableToLoadPluginInformation"),
        context: { module: "admin.plugins", action: "openEditor", pluginId: plugin.id }
      });
      setIsEditorOpen(false);
    } finally {
      if (requestVersion === editorRequestVersion.current) {
        setIsEditorLoading(false);
      }
    }
  };

  const savePlugin = async () => {
    if (!editingPlugin || !editorForm.name.trim()) return;
    try {
      setIsSaving(true);
      await adminApi.updateAdminPlugin(editingPlugin.id, {
        name: editorForm.name.trim(),
        short_description: editorForm.short_description.trim() || null,
        description: editorForm.description.trim() || null,
        icon_url: editorForm.icon_url.trim() || null,
        repo_url: editorForm.repo_url.trim() || null,
        zone_slug: editorForm.zone_slug.trim() || null,
        tags: splitTags(editorForm.tags),
        is_featured: editorForm.is_featured
      });
      notifySuccess(copy("admin:auto.plugins.pluginInformationUpdated"));
      setIsEditorOpen(false);
      await fetchPlugins();
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.plugins.failedToUpdatePluginInformation"),
        userMessage: copy("admin:auto.plugins.unableToUpdatePluginInformation"),
        context: { module: "admin.plugins", action: "savePlugin", pluginId: editingPlugin.id }
      });
    } finally {
      setIsSaving(false);
    }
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
                          <div className="relative flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-md bg-primary/10">
                            <Package className="h-4 w-4 text-primary" />
                            {isGitHubRepositoryIconUrl(plugin.icon_url, plugin.repo_url) && (
                              <img
                                src={plugin.icon_url ?? ""}
                                alt=""
                                className="absolute inset-0 h-full w-full object-cover"
                                onError={(event) => event.currentTarget.remove()}
                              />
                            )}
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
                        <DropdownMenu modal={false}>
                          <DropdownMenuTrigger asChild>
                            <Button variant="ghost" size="icon">
                              <MoreHorizontal className="h-4 w-4" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem onClick={() => void openEditor(plugin)}>
                              <Pencil className="mr-2 h-4 w-4" />
                              {copy("admin:auto.plugins.editInformation")}
                            </DropdownMenuItem>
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

      <Dialog open={isEditorOpen} onOpenChange={(open) => {
        setIsEditorOpen(open);
        if (!open) editorRequestVersion.current += 1;
      }}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.plugins.editPluginInformation")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.plugins.editPluginInformationDescription")}</DialogDescription>
          </DialogHeader>
          {isEditorLoading ? (
            <div className="py-8 text-center text-sm text-muted-foreground">{copy("admin:auto.categories.loading")}</div>
          ) : (
            <div className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label>{copy("admin:auto.categories.name")}</Label>
                  <Input value={editorForm.name} onChange={(event) => setEditorForm({ ...editorForm, name: event.target.value })} />
                </div>
                <div className="space-y-2">
                  <Label>{copy("admin:auto.plugins.shortDescription")}</Label>
                  <Input value={editorForm.short_description} onChange={(event) => setEditorForm({ ...editorForm, short_description: event.target.value })} />
                </div>
              </div>
              <div className="space-y-2">
                <Label>{copy("admin:auto.plugins.detailDescription")}</Label>
                <Textarea value={editorForm.description} onChange={(event) => setEditorForm({ ...editorForm, description: event.target.value })} />
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label>{copy("admin:auto.plugins.iconAddress")}</Label>
                  <Input value={editorForm.icon_url} onChange={(event) => setEditorForm({ ...editorForm, icon_url: event.target.value })} />
                  <p className="text-xs text-muted-foreground">{copy("admin:auto.plugins.iconAddressHint")}</p>
                </div>
                <div className="space-y-2">
                  <Label>{copy("admin:auto.plugins.repositoryAddress")}</Label>
                  <Input value={editorForm.repo_url} onChange={(event) => setEditorForm({ ...editorForm, repo_url: event.target.value })} />
                </div>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label>{copy("admin:auto.plugins.zoneSlug")}</Label>
                  <Input value={editorForm.zone_slug} onChange={(event) => setEditorForm({ ...editorForm, zone_slug: event.target.value })} />
                </div>
                <div className="space-y-2">
                  <Label>{copy("admin:auto.plugins.tags")}</Label>
                  <Input value={editorForm.tags} onChange={(event) => setEditorForm({ ...editorForm, tags: event.target.value })} />
                </div>
              </div>
              <div className="flex items-center justify-between rounded-md border p-3">
                <div>
                  <Label>{copy("admin:auto.plugins.recommend")}</Label>
                  <p className="mt-1 text-sm text-muted-foreground">{copy("admin:auto.plugins.recommendPluginHint")}</p>
                </div>
                <Switch checked={editorForm.is_featured} onCheckedChange={(is_featured) => setEditorForm({ ...editorForm, is_featured })} />
              </div>
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsEditorOpen(false)} disabled={isSaving}>{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button onClick={() => void savePlugin()} disabled={isEditorLoading || isSaving || !editorForm.name.trim()}>
              {isSaving ? copy("admin:auto.plugins.saving") : copy("admin:auto.categories.save")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
