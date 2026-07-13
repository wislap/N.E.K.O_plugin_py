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
        title: "获取成员列表失败",
        userMessage: "无法加载 Market 成员，请稍后重试。",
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
      notifySuccess("Market 访问状态已更新");
    } catch (error) {
      reportError(error, {
        title: "更新成员失败",
        userMessage: "无法更新 Market 访问状态。",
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
          <h2 className="text-2xl font-bold">Market 成员</h2>
          <p className="text-muted-foreground">这里管理 Market 访问状态；角色和权限由 Auth 统一管理。</p>
        </div>
        <Button asChild variant="outline">
          <a href={authAuthorizationUrl("market")}>
            <ShieldCheck className="mr-2 h-4 w-4" />
            管理角色权限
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
              placeholder="搜索用户名或邮箱..."
              value={searchQuery}
            />
          </div>
        </CardHeader>
        <CardContent>
          <div className="mb-4 flex flex-col gap-3 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
            <span>共 {total} 个成员{debouncedSearch ? `，正在搜索“${debouncedSearch}”` : ""}</span>
            <div className="flex items-center gap-2">
              <span>每页</span>
              <Select value={String(pageSize)} onValueChange={(value) => { setPageSize(Number(value)); setPage(1); }}>
                <SelectTrigger className="h-8 w-20"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {[10, 20, 50, 100].map((size) => <SelectItem key={size} value={String(size)}>{size}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          </div>

          {isLoading ? <div className="py-8 text-center">加载中...</div> : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>成员</TableHead>
                  <TableHead>邮箱</TableHead>
                  <TableHead>Auth User ID</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>加入时间</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {users.length === 0 ? (
                  <TableRow><TableCell className="py-8 text-center" colSpan={6}>暂无成员数据</TableCell></TableRow>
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
                            <small className="text-muted-foreground">@{user.username}{isSelf ? " · 当前登录" : ""}</small>
                          </span>
                        </div>
                      </TableCell>
                      <TableCell><span className="flex items-center gap-1 text-muted-foreground"><Mail className="h-3 w-3" />{user.email}</span></TableCell>
                      <TableCell><code className="line-clamp-1 max-w-52 rounded bg-muted px-1.5 py-0.5 text-xs">{user.auth_user_id || "尚未关联"}</code></TableCell>
                      <TableCell>
                        {user.is_active ? (
                          <Badge className="border-green-500/20 bg-green-500/10 text-green-600" variant="outline"><CheckCircle className="mr-1 h-3 w-3" />可访问</Badge>
                        ) : (
                          <Badge className="border-red-500/20 bg-red-500/10 text-red-600" variant="outline"><Ban className="mr-1 h-3 w-3" />已阻止</Badge>
                        )}
                      </TableCell>
                      <TableCell><span className="flex items-center gap-1 text-sm text-muted-foreground"><Calendar className="h-3 w-3" />{new Date(user.created_at).toLocaleDateString()}</span></TableCell>
                      <TableCell className="text-right">
                        <Button disabled={isSelf} onClick={() => openAccessDialog(user)} size="sm" variant="ghost">
                          <Edit className="mr-2 h-4 w-4" />访问状态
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
              <span className="text-sm text-muted-foreground">第 {page} / {totalPages} 页</span>
              <div className="flex gap-2">
                <Button disabled={page <= 1} onClick={() => setPage((value) => value - 1)} size="sm" variant="outline">上一页</Button>
                <Button disabled={page >= totalPages} onClick={() => setPage((value) => value + 1)} size="sm" variant="outline">下一页</Button>
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Dialog open={isEditOpen} onOpenChange={setIsEditOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Market 访问状态</DialogTitle>
            <DialogDescription>只影响该成员能否进入 Market，不影响 Auth 账号和其他网站。</DialogDescription>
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
            <Button onClick={() => setIsEditOpen(false)} variant="outline">取消</Button>
            <Button disabled={isSaving} onClick={saveMarketAccess}>{isSaving ? "保存中..." : "保存"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
