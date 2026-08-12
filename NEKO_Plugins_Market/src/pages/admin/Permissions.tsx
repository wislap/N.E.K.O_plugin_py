import { copy } from "../../i18n/index.js";
import { ExternalLink, ShieldCheck } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { authAuthorizationUrl } from "@/services/oauth";


export default function AdminPermissions() {
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold">{copy("admin:auto.adminModules.permissionManagement")}</h2>
        <p className="text-muted-foreground">{copy("admin:auto.permissions.theMarketSPermissionDirectoryRolesAndMember")}</p>
      </div>

      <Card className="max-w-3xl">
        <CardHeader>
          <div className="mb-2 flex h-11 w-11 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <CardTitle>{copy("admin:auto.permissions.goToTheAuthPermissionsCenter")}</CardTitle>
          <CardDescription>
            {copy("admin:auto.permissions.manageMarketPermissionTypesSystemRolesCustomRoles")}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="rounded-lg border bg-muted/30 p-4 text-sm text-muted-foreground">
            {copy("admin:auto.permissions.marketOnlyChecksStablePermissionCodesAtThe")}
          </div>
          <Button asChild>
            <a href={authAuthorizationUrl("market")}>
              {copy("admin:auto.permissions.openTheAuthPermissionCenter")}
              <ExternalLink className="ml-2 h-4 w-4" />
            </a>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
