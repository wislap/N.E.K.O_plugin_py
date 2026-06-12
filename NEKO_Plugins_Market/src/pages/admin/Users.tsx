import { useEffect, useMemo, useState } from "react";
import {
  Ban,
  Calendar,
  CheckCircle,
  Edit,
  Mail,
  Search,
  Shield,
  User
} from "lucide-react";
import { useAdminSession } from "@/admin/session";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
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
import { adminApi, type Role, type User as UserType } from "@/services/adminApi";
import { notifySuccess, reportError } from "@/lib/error-reporting";
import { toast } from "sonner";

function roleIds(user: UserType | null) {
  return user?.roles?.map((role) => role.id) ?? [];
}

function sameIds(left: number[], right: number[]) {
  if (left.length !== right.length) return false;
  const leftSet = new Set(left);
  return right.every((id) => leftSet.has(id));
}

export default function AdminUsers() {
  const { user: currentUser, permissions: sessionPermissions } = useAdminSession();
  const [users, setUsers] = useState<UserType[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRolesLoading, setIsRolesLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [selectedUser, setSelectedUser] = useState<UserType | null>(null);
  const [isEditOpen, setIsEditOpen] = useState(false);
  const [editIsAdmin, setEditIsAdmin] = useState(false);
  const [editIsActive, setEditIsActive] = useState(true);
  const [editRoleIds, setEditRoleIds] = useState<number[]>([]);

  const currentLevel = sessionPermissions?.level ?? 0;
  const isSuperAdmin = Boolean(sessionPermissions?.is_super_admin || sessionPermissions?.is_admin);
  const canAssignRoles = Boolean(
    isSuperAdmin ||
      sessionPermissions?.permissions.includes("*") ||
      sessionPermissions?.permissions.includes("system:role")
  );

  const assignableRoles = useMemo(() => {
    return roles.filter((role) => {
      if (role.code === "super_admin") return false;
      if (role.is_active === false) return false;
      if (isSuperAdmin) return true;
      return role.level < currentLevel;
    });
  }, [currentLevel, isSuperAdmin, roles]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchQuery.trim());
      setPage(1);
    }, 300);

    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  useEffect(() => {
    void fetchUsers();
  }, [debouncedSearch, page, pageSize]);

  useEffect(() => {
    if (canAssignRoles) {
      void fetchRoles();
    }
  }, [canAssignRoles]);

  const isCurrentUser = (user: UserType | null) => Boolean(
    currentUser && user && currentUser.id === user.id
  );

  const canManageUser = (user: UserType | null) => {
    if (!user) return false;
    if (isCurrentUser(user)) return false;
    if (isSuperAdmin) return true;
    if (user.is_admin) return false;
    return (user.level ?? 0) < currentLevel;
  };

  async function fetchUsers() {
    try {
      setIsLoading(true);
      const data = await adminApi.getUsers({
        q: debouncedSearch || undefined,
        page,
        page_size: pageSize
      });
      setUsers(data.items);
      setTotal(data.total);
      setTotalPages(data.total_pages ?? 0);
    } catch (error) {
      reportError(error, {
        title: "获取成员列表失败",
        userMessage: "无法加载 Market 成员，请稍后重试。",
        context: { module: "admin.users", action: "fetchUsers", debouncedSearch, page, pageSize }
      });
      setUsers([]);
      setTotal(0);
      setTotalPages(0);
    } finally {
      setIsLoading(false);
    }
  }

  async function fetchRoles() {
    try {
      setIsRolesLoading(true);
      const data = await adminApi.getRoles();
      setRoles(data);
    } catch (error) {
      reportError(error, {
        title: "获取角色失败",
        userMessage: "无法加载可分配角色，请检查权限。",
        context: { module: "admin.users", action: "fetchRoles" }
      });
      setRoles([]);
    } finally {
      setIsRolesLoading(false);
    }
  }

  function handleEdit(user: UserType) {
    if (!isCurrentUser(user) && !canManageUser(user)) {
      return;
    }
    setSelectedUser(user);
    setEditIsAdmin(user.is_admin);
    setEditIsActive(user.is_active);
    setEditRoleIds(roleIds(user));
    setIsEditOpen(true);
  }

  async function handleSave() {
    if (!selectedUser) return;
    const isSelf = isCurrentUser(selectedUser);

    if (isSelf && selectedUser.is_admin && !editIsAdmin) {
      toast.error("不能降级当前登录用户");
      setEditIsAdmin(true);
      return;
    }
    if (isSelf && selectedUser.is_active && !editIsActive) {
      toast.error("不能禁用当前登录用户");
      setEditIsActive(true);
      return;
    }
    if (!isSelf && !canManageUser(selectedUser)) {
      toast.error("只能管理等级低于自己的成员");
      return;
    }

    try {
      const payload: Partial<UserType> = {};
      if (!isSelf) {
        payload.is_active = editIsActive;
      }
      if (isSuperAdmin && !isSelf) {
        payload.is_admin = editIsAdmin;
      }

      if (Object.keys(payload).length > 0) {
        await adminApi.updateUser(selectedUser.id, payload);
      }

      const originalRoleIds = roleIds(selectedUser);
      const shouldAssignRoles =
        canAssignRoles &&
        !isSelf &&
        !editIsAdmin &&
        !sameIds(originalRoleIds, editRoleIds);
      if (shouldAssignRoles) {
        await adminApi.assignRolesToUser(selectedUser.id, editRoleIds);
      }

      await fetchUsers();
      setIsEditOpen(false);
      notifySuccess("成员权限已更新");
    } catch (error) {
      reportError(error, {
        title: "更新成员失败",
        userMessage: "成员权限保存失败，请检查角色或权限边界。",
        context: { module: "admin.users", action: "updateUser", userId: selectedUser.id }
      });
    }
  }

  function toggleEditRole(roleId: number) {
    setEditRoleIds((prev) => (
      prev.includes(roleId)
        ? prev.filter((id) => id !== roleId)
        : [...prev, roleId]
    ));
  }

  function renderUserRoles(user: UserType) {
    if (user.is_admin) {
      return (
        <Badge className="border-violet-500/20 bg-violet-500/10 text-violet-600 hover:bg-violet-500/10">
          <Shield className="mr-1 h-3 w-3" />
          超级管理员
        </Badge>
      );
    }

    const userRoles = user.roles ?? [];
    if (userRoles.length === 0) {
      return (
        <Badge variant="outline">
          <User className="mr-1 h-3 w-3" />
          普通成员
        </Badge>
      );
    }

    return (
      <div className="flex max-w-md flex-wrap gap-1">
        {userRoles.slice(0, 3).map((role) => (
          <Badge key={role.id} variant="outline">
            {role.name}
          </Badge>
        ))}
        {userRoles.length > 3 && (
          <Badge variant="secondary">+{userRoles.length - 3}</Badge>
        )}
      </div>
    );
  }

  const selectedIsSelf = isCurrentUser(selectedUser);
  const selectedCanManage = canManageUser(selectedUser);
  const showSuperAdminControl = isSuperAdmin && selectedUser && !selectedIsSelf;
  const showActiveControl = selectedUser && !selectedIsSelf && selectedCanManage;
  const showRoleControl =
    selectedUser &&
    canAssignRoles &&
    !selectedIsSelf &&
    selectedCanManage &&
    !editIsAdmin;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold">Market 成员</h2>
        <p className="text-muted-foreground">
          账号由 Ory 管理，这里只管理 Market 业务权限。
        </p>
      </div>

      <Card>
        <CardHeader className="pb-3">
          <div className="relative">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="搜索用户名或邮箱..."
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="pl-10"
            />
          </div>
        </CardHeader>
        <CardContent>
          <div className="mb-4 flex flex-col gap-3 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
            <div>
              共 {total} 个成员
              {debouncedSearch && <span>，正在搜索 “{debouncedSearch}”</span>}
            </div>
            <div className="flex items-center gap-2">
              <span>每页</span>
              <Select
                value={String(pageSize)}
                onValueChange={(value) => {
                  setPageSize(Number(value));
                  setPage(1);
                }}
              >
                <SelectTrigger className="h-8 w-20">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="10">10</SelectItem>
                  <SelectItem value="20">20</SelectItem>
                  <SelectItem value="50">50</SelectItem>
                  <SelectItem value="100">100</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {isLoading ? (
            <div className="py-8 text-center">加载中...</div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>成员</TableHead>
                  <TableHead>邮箱</TableHead>
                  <TableHead>Ory Subject</TableHead>
                  <TableHead>角色</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>加入时间</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {users.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="py-8 text-center">
                      暂无成员数据
                    </TableCell>
                  </TableRow>
                ) : (
                  users.map((user) => {
                    const isSelf = isCurrentUser(user);
                    const canEdit = isSelf || canManageUser(user);
                    return (
                      <TableRow key={user.id}>
                        <TableCell>
                          <div className="flex items-center gap-3">
                            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-primary/10">
                              <User className="h-4 w-4 text-primary" />
                            </div>
                            <div>
                              <div className="font-medium">{user.display_name || user.username}</div>
                              <div className="text-xs text-muted-foreground">
                                @{user.username}{isSelf ? " · 当前登录" : ""}
                              </div>
                            </div>
                          </div>
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-1 text-muted-foreground">
                            <Mail className="h-3 w-3" />
                            {user.email}
                          </div>
                        </TableCell>
                        <TableCell>
                          <code className="line-clamp-1 max-w-48 rounded bg-muted px-1.5 py-0.5 text-xs">
                            {user.ory_subject || "-"}
                          </code>
                        </TableCell>
                        <TableCell>{renderUserRoles(user)}</TableCell>
                        <TableCell>
                          {user.is_active ? (
                            <Badge variant="outline" className="border-green-500/20 bg-green-500/10 text-green-600">
                              <CheckCircle className="mr-1 h-3 w-3" />
                              可访问 Market
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="border-red-500/20 bg-red-500/10 text-red-600">
                              <Ban className="mr-1 h-3 w-3" />
                              已阻止
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-1 text-sm text-muted-foreground">
                            <Calendar className="h-3 w-3" />
                            {new Date(user.created_at).toLocaleDateString()}
                          </div>
                        </TableCell>
                        <TableCell className="text-right">
                          {canEdit && (
                            <Button variant="ghost" size="sm" onClick={() => handleEdit(user)}>
                              <Edit className="mr-2 h-4 w-4" />
                              权限
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })
                )}
              </TableBody>
            </Table>
          )}

          {!isLoading && totalPages > 1 && (
            <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="text-sm text-muted-foreground">
                第 {page} / {totalPages} 页
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage((current) => Math.max(1, current - 1))}
                  disabled={page <= 1}
                >
                  上一页
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
                  disabled={page >= totalPages}
                >
                  下一页
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={isEditOpen} onOpenChange={setIsEditOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>Market 权限</DialogTitle>
            <DialogDescription>
              账号资料来自 Ory，这里只调整 Market 内部访问和角色。
            </DialogDescription>
          </DialogHeader>

          {selectedUser && (
            <div className="space-y-5">
              <div className="rounded-lg border bg-muted/30 p-4 text-sm">
                <div className="font-medium">{selectedUser.display_name || selectedUser.username}</div>
                <div className="mt-1 text-muted-foreground">{selectedUser.email}</div>
                <code className="mt-2 block break-all rounded bg-background px-2 py-1 text-xs">
                  {selectedUser.ory_subject || "-"}
                </code>
              </div>

              {showActiveControl && (
                <div className="flex items-center justify-between rounded-lg border p-4">
                  <div>
                    <Label>Market 访问</Label>
                    <p className="text-sm text-muted-foreground">只影响 Market，不影响 Ory 账号。</p>
                  </div>
                  <Switch checked={editIsActive} onCheckedChange={setEditIsActive} />
                </div>
              )}

              {showSuperAdminControl && (
                <div className="flex items-center justify-between rounded-lg border p-4">
                  <div>
                    <Label>Market 超级管理员</Label>
                    <p className="text-sm text-muted-foreground">拥有 Market 内所有业务权限。</p>
                  </div>
                  <Switch checked={editIsAdmin} onCheckedChange={setEditIsAdmin} />
                </div>
              )}

              {showRoleControl && (
                <div className="space-y-3">
                  <Label>业务角色</Label>
                  <ScrollArea className="h-56 rounded-lg border p-3">
                    {isRolesLoading ? (
                      <div className="py-6 text-center text-sm text-muted-foreground">角色加载中...</div>
                    ) : assignableRoles.length === 0 ? (
                      <div className="py-6 text-center text-sm text-muted-foreground">没有可分配角色</div>
                    ) : (
                      <div className="space-y-2">
                        {assignableRoles.map((role) => (
                          <label
                            key={role.id}
                            className="flex cursor-pointer items-start gap-3 rounded-lg p-2 hover:bg-muted"
                          >
                            <Checkbox
                              checked={editRoleIds.includes(role.id)}
                              onCheckedChange={() => toggleEditRole(role.id)}
                              className="mt-1"
                            />
                            <span className="flex-1">
                              <span className="font-medium">{role.name}</span>
                              <span className="ml-2 text-xs text-muted-foreground">等级 {role.level}</span>
                              {role.description && (
                                <span className="block text-sm text-muted-foreground">{role.description}</span>
                              )}
                            </span>
                          </label>
                        ))}
                      </div>
                    )}
                  </ScrollArea>
                </div>
              )}
            </div>
          )}

          <DialogFooter>
            <Button variant="outline" onClick={() => setIsEditOpen(false)}>
              取消
            </Button>
            <Button onClick={handleSave}>保存</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
