import { ExternalLink, ShieldCheck } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { authAuthorizationUrl } from "@/services/oauth";


export default function AdminPermissions() {
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold">权限管理</h2>
        <p className="text-muted-foreground">Market 的权限目录、角色和成员授权由 Auth 统一管理。</p>
      </div>

      <Card className="max-w-3xl">
        <CardHeader>
          <div className="mb-2 flex h-11 w-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <CardTitle>前往 Auth 权限中心</CardTitle>
          <CardDescription>
            在同一个页面管理 Market 权限类型、系统角色、自定义角色和成员授权；修改后立即作用于 Market。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="rounded-lg border bg-muted/30 p-4 text-sm text-muted-foreground">
            Market 只在业务入口检查稳定权限码，不再保存或修改本地角色关系。
          </div>
          <Button asChild>
            <a href={authAuthorizationUrl("market")}>
              打开 Auth 权限中心
              <ExternalLink className="ml-2 h-4 w-4" />
            </a>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
