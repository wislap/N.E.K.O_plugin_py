import { copy, currentLocale } from "../../i18n/index.js";
import { formatDate } from "../../i18n/format.js";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Ban, Calendar, CheckCircle, Edit, Mail, Search, ShieldCheck, User } from "lucide-react";

import { useAdminSession } from "@/admin/session";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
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
import { notifySuccess, reportError } from "@/lib/error-reporting";
import { adminApi, type User as UserType } from "@/services/adminApi";
import { authAuthorizationUrl } from "@/services/oauth";


export default function AdminUsers() {
  const { user: currentUser } = useAdminSession();
  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selectedUser, setSelectedUser] = useState<UserType | null>(null);
  const [editIsActive, setEditIsActive] = useState(true);
  const [isEditOpen, setIsEditOpen] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchQuery.trim());
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const usersQuery = useQuery({
    queryKey: ["admin", "users", debouncedSearch, page, pageSize],
    queryFn: () => adminApi.getUsers({
        q: debouncedSearch || undefined,
        page,
        page_size: pageSize
      })
  });
  const users = usersQuery.data?.items ?? [];
  const total = usersQuery.data?.total ?? 0;
  const totalPages = usersQuery.data?.total_pages ?? 0;
  const isLoading = usersQuery.isPending || usersQuery.isFetching;

  useEffect(() => {
    if (usersQuery.error) {
      reportError(usersQuery.error, {
        title: copy("admin:auto.users.failedToGetMemberList"),
        userMessage: copy("admin:auto.users.unableToLoadMarketMembersPleaseTryAgain"),
        context: { module: "admin.users", action: "fetchUsers", debouncedSearch, page, pageSize }
      });
    }
  }, [debouncedSearch, page, pageSize, usersQuery.error]);

  function openAccessDialog(user: UserType) {
    setSelectedUser(user);
    setEditIsActive(user.is_active);
    setIsEditOpen(true);
  }

  async function saveMarketAccess() {
    if (!selectedUser || selectedUser.id === currentUser?.id) return;
    try {
      setIsSaving(true);
      await adminApi.updateUser(selectedUser.id, { is_active: editIsActive });
      await usersQuery.refetch();
      setIsEditOpen(false);
      notifySuccess(copy("admin:auto.users.marketAccessStatusUpdated"));
    } catch (error) {
      reportError(error, {
        title: copy("admin:auto.users.failedToUpdateMembers"),
        userMessage: copy("admin:auto.users.unableToUpdateMarketAccessStatus"),
        context: { module: "admin.users", action: "updateMarketAccess", userId: selectedUser.id }
      });
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-2xl font-bold">{copy("admin:auto.users.marketMember")}</h2>
          <p className="text-muted-foreground">{copy("admin:auto.users.marketAccessStatusIsManagedHereRolesAnd")}</p>
        </div>
        <Button asChild variant="outline">
          <a href={authAuthorizationUrl("market")}>
            <ShieldCheck className="mr-2 h-4 w-4" />
            {copy("admin:auto.users.manageRolePermissions")}
          </a>
        </Button>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <div className="relative">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-10"
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder={copy("admin:auto.users.searchForUsernameOrEmail")}
              value={searchQuery}
            />
          </div>
        </CardHeader>
        <CardContent>
          <div className="mb-4 flex flex-col gap-3 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
            <span>{copy("admin:auto.plugins.common")} {total} {copy("admin:auto.users.members")}{debouncedSearch ? copy("admin:auto.users.searchingForValue", { value1: debouncedSearch }) : ""}</span>
            <div className="flex items-center gap-2">
              <span>{copy("admin:auto.users.perPage")}</span>
              <Select value={String(pageSize)} onValueChange={(value) => { setPageSize(Number(value)); setPage(1); }}>
                <SelectTrigger className="h-8 w-20"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {[10, 20, 50, 100].map((size) => <SelectItem key={size} value={String(size)}>{size}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>

          {isLoading ? <div className="py-8 text-center">{copy("admin:auto.categories.loading")}</div> : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{copy("admin:auto.users.member")}</TableHead>
                  <TableHead>{copy("admin:auto.users.mail")}</TableHead>
                  <TableHead>Auth User ID</TableHead>
                  <TableHead>{copy("admin:auto.plugins.state")}</TableHead>
                  <TableHead>{copy("admin:auto.users.joinTime")}</TableHead>
                  <TableHead className="text-right">{copy("admin:auto.categories.operate")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {users.length === 0 ? (
                  <TableRow><TableCell className="py-8 text-center" colSpan={6}>{copy("admin:auto.users.noMemberDataYet")}</TableCell></TableRow>
                ) : users.map((user) => {
                  const isSelf = user.id === currentUser?.id;
                  return (
                    <TableRow key={user.id}>
                      <TableCell>
                        <div className="flex items-center gap-3">
                          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary/10">
                            <User className="h-4 w-4 text-primary" />
                          </span>
                          <span>
                            <strong className="block font-medium">{user.display_name || user.username}</strong>
                            <small className="text-muted-foreground">@{user.username}{isSelf ? copy("admin:auto.users.currentLogin") : ""}</small>
                          </span>
                        </div>
                      </TableCell>
                      <TableCell><span className="flex items-center gap-1 text-muted-foreground"><Mail className="h-3 w-3" />{user.email}</span></TableCell>
                      <TableCell><code className="line-clamp-1 max-w-52 rounded bg-muted px-1.5 py-0.5 text-xs">{user.auth_user_id || copy("admin:auto.users.notYetAssociated")}</code></TableCell>
                      <TableCell>
                        {user.is_active ? (
                          <Badge className="border-green-500/20 bg-green-500/10 text-green-600" variant="outline"><CheckCircle className="mr-1 h-3 w-3" />{copy("admin:auto.users.accessible")}</Badge>
                        ) : (
                          <Badge className="border-red-500/20 bg-red-500/10 text-red-600" variant="outline"><Ban className="mr-1 h-3 w-3" />{copy("admin:auto.users.blocked")}</Badge>
                        )}
                      </TableCell>
                      <TableCell><span className="flex items-center gap-1 text-sm text-muted-foreground"><Calendar className="h-3 w-3" />{formatDate(user.created_at, currentLocale())}</span></TableCell>
                      <TableCell className="text-right">
                        <Button disabled={isSelf} onClick={() => openAccessDialog(user)} size="sm" variant="ghost">
                          <Edit className="mr-2 h-4 w-4" />{copy("admin:auto.users.accessStatus")}
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}

          {!isLoading && totalPages > 1 ? (
            <div className="mt-4 flex items-center justify-between">
              <span className="text-sm text-muted-foreground">{copy("admin:auto.plugins.no")} {page} / {totalPages} {copy("admin:auto.plugins.page")}</span>
              <div className="flex gap-2">
                <Button disabled={page <= 1} onClick={() => setPage((value) => value - 1)} size="sm" variant="outline">{copy("admin:auto.plugins.previousPage")}</Button>
                <Button disabled={page >= totalPages} onClick={() => setPage((value) => value + 1)} size="sm" variant="outline">{copy("admin:auto.plugins.nextPage")}</Button>
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Dialog open={isEditOpen} onOpenChange={setIsEditOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{copy("admin:auto.users.marketAccessStatus")}</DialogTitle>
            <DialogDescription>{copy("admin:auto.users.itOnlyAffectsTheMemberSAbilityTo")}</DialogDescription>
          </DialogHeader>
          {selectedUser ? (
            <div className="flex items-center justify-between rounded-lg border p-4">
              <div>
                <strong className="block">{selectedUser.display_name || selectedUser.username}</strong>
                <span className="text-sm text-muted-foreground">{selectedUser.email}</span>
              </div>
              <Switch checked={editIsActive} onCheckedChange={setEditIsActive} />
            </div>
          ) : null}
          <DialogFooter>
            <Button onClick={() => setIsEditOpen(false)} variant="outline">{copy("admin:auto.reviewApprovalGatePanel.cancel")}</Button>
            <Button disabled={isSaving} onClick={saveMarketAccess}>{isSaving ? copy("admin:auto.users.saving") : copy("admin:auto.categories.save")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
