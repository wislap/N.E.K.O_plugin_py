import { copy } from "../../i18n/index.js";
import { Link } from "react-router-dom";
import {
  Users,
  Puzzle,
  CheckCircle,
  Clock,
  TrendingUp,
  Activity,
  Shield,
  AlertTriangle
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  canAccessAdminPermission,
} from "@/services/adminApi";
import { getAdminModules } from "@/lib/adminModules";
import type { AdminModule } from "@/lib/adminModules";
import { useAdminSession } from "@/admin/session";
import { useDashboardStats } from "@/admin/dashboardQueries";

function flattenModules(modules: AdminModule[]): AdminModule[] {
  return modules.flatMap((module) => [module, ...(module.children ? flattenModules(module.children) : [])]);
}

export default function AdminDashboard() {
  const adminModuleByKey = Object.fromEntries(
    flattenModules(getAdminModules()).map((module) => [module.key, module])
  );
  const { permissions } = useAdminSession();
  const { data, isLoading } = useDashboardStats();
  const stats = data ?? {
    totalUsers: 0,
    totalPlugins: 0,
    pendingPlugins: 0,
    approvedPlugins: 0,
    rejectedPlugins: 0,
    recentUsers: 0,
    recentPlugins: 0
  };

  const canReviewPlugins = canAccessAdminPermission(permissions, "plugin:review");
  const canManageUsers = canAccessAdminPermission(permissions, "system:user");
  const canManagePermissions = canAccessAdminPermission(permissions, "authorization:manage");
  const canManageSettings = canAccessAdminPermission(permissions, "system:settings");
  const canViewLogs = canAccessAdminPermission(permissions, "system:logs");
  const canManageCategories = canAccessAdminPermission(permissions, "plugin:category");
  const canManageZones = canAccessAdminPermission(permissions, "plugin:zone");
  const canManageSignatures = canAccessAdminPermission(permissions, "plugin:signature");

  const statCards = [
    {
      title: copy("admin:auto.dashboard.totalNumberOfUsers"),
      value: stats.totalUsers,
      icon: Users,
      trend: copy("admin:auto.dashboard.valueNewThisWeek", { value1: stats.recentUsers }),
      color: "text-blue-500",
      bgColor: "bg-blue-500/10",
      visible: canManageUsers
    },
    {
      title: copy("admin:auto.dashboard.totalNumberOfPlugins"),
      value: stats.totalPlugins,
      icon: Puzzle,
      trend: copy("admin:auto.dashboard.valueNewThisWeek", { value1: stats.recentPlugins }),
      color: "text-purple-500",
      bgColor: "bg-purple-500/10",
      visible: canReviewPlugins
    },
    {
      title: copy("admin:auto.dashboard.plugInsToBeReviewed"),
      value: stats.pendingPlugins,
      icon: Clock,
      trend: copy("admin:auto.dashboard.needToBeProcessed"),
      color: "text-yellow-500",
      bgColor: "bg-yellow-500/10",
      visible: canReviewPlugins
    },
    {
      title: copy("admin:auto.dashboard.plugInPassed"),
      value: stats.approvedPlugins,
      icon: CheckCircle,
      trend: copy("admin:auto.dashboard.alreadyOnline"),
      color: "text-green-500",
      bgColor: "bg-green-500/10",
      visible: canReviewPlugins
    }
  ].filter((card) => card.visible);

  const quickActions = [
    {
      title: adminModuleByKey.pluginReview.label,
      href: adminModuleByKey.reviewWorkspace.path,
      value: copy("admin:auto.dashboard.valuePending", { value1: stats.pendingPlugins }),
      icon: Clock,
      color: "text-yellow-500",
      visible: canReviewPlugins
    },
    {
      title: adminModuleByKey.users.label,
      href: adminModuleByKey.users.path,
      value: copy("admin:auto.dashboard.valueUsers", { value1: stats.totalUsers }),
      icon: Users,
      color: "text-blue-500",
      visible: canManageUsers
    },
    {
      title: adminModuleByKey.permissions.label,
      href: adminModuleByKey.permissions.path,
      value: copy("admin:auto.dashboard.rolesAndPermissions"),
      icon: Shield,
      color: "text-primary",
      visible: canManagePermissions
    },
    {
      title: adminModuleByKey.logs.label,
      href: adminModuleByKey.logs.path,
      value: copy("admin:auto.dashboard.realTimeMonitoring"),
      icon: AlertTriangle,
      color: "text-orange-500",
      visible: canViewLogs
    }
  ].filter((action) => action.visible);

  const statusItems = [
    { title: copy("admin:auto.dashboard.plugInReviewService"), visible: canReviewPlugins },
    { title: copy("admin:auto.dashboard.permissionSystem"), visible: canManagePermissions },
    { title: copy("admin:auto.dashboard.systemConfiguration"), visible: canManageSettings },
    { title: copy("admin:auto.dashboard.logService"), visible: canViewLogs },
    { title: copy("admin:auto.dashboard.classificationConfiguration"), visible: canManageCategories },
    { title: copy("admin:auto.dashboard.partitionConfiguration"), visible: canManageZones },
    { title: copy("admin:auto.dashboard.signatureService"), visible: canManageSignatures }
  ].filter((item) => item.visible);

  return (
    <div className="space-y-6">
      {/* 统计卡片 */}
      {statCards.length > 0 && (
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
        {statCards.map((card, index) => {
          const Icon = card.icon;
          return (
            <Card key={index}>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-sm font-medium">
                  {card.title}
                </CardTitle>
                <div className={`${card.bgColor} p-2 rounded-lg`}>
                  <Icon className={`h-4 w-4 ${card.color}`} />
                </div>
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold">
                  {isLoading ? "-" : card.value}
                </div>
                <p className="text-xs text-muted-foreground">
                  {card.trend}
                </p>
              </CardContent>
            </Card>
          );
        })}
      </div>
      )}

      {/* 快捷操作 */}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {quickActions.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle className="text-lg flex items-center gap-2">
              <Activity className="h-5 w-5 text-primary" />
              {copy("admin:auto.dashboard.quickOperation")}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {quickActions.map((action) => {
              const Icon = action.icon;
              return (
                <Link
                  key={action.href}
                  to={action.href}
                  className="flex items-center justify-between p-3 rounded-lg hover:bg-muted transition-colors"
                >
                  <div className="flex items-center gap-3">
                    <Icon className={`h-4 w-4 ${action.color}`} />
                    <span>{action.title}</span>
                  </div>
                  <span className="text-sm text-muted-foreground">
                    {action.value}
                  </span>
                </Link>
              );
            })}
          </CardContent>
        </Card>
        )}

        {statusItems.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle className="text-lg flex items-center gap-2">
              <Shield className="h-5 w-5 text-primary" />
              {copy("admin:auto.dashboard.systemStatus")}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {statusItems.map((item) => (
              <div key={item.title} className="flex items-center justify-between">
                <span className="text-sm">{item.title}</span>
                <span className="flex items-center gap-1 text-sm text-green-500">
                  <span className="h-2 w-2 rounded-full bg-green-500" />
                  {copy("admin:auto.dashboard.available")}
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
        )}

        {canReviewPlugins && (
        <Card>
          <CardHeader>
            <CardTitle className="text-lg flex items-center gap-2">
              <TrendingUp className="h-5 w-5 text-primary" />
              {copy("admin:auto.dashboard.plugInStatistics")}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div>
              <div className="flex justify-between text-sm mb-1">
                <span>{copy("admin:auto.reviewArchivePresentation.passed")}</span>
                <span className="text-muted-foreground">
                  {stats.approvedPlugins}
                </span>
              </div>
              <div className="h-2 bg-muted rounded-full overflow-hidden">
                <div
                  className="h-full bg-green-500 rounded-full"
                  style={{
                    width: `${stats.totalPlugins > 0 ? (stats.approvedPlugins / stats.totalPlugins) * 100 : 0}%`
                  }}
                />
              </div>
            </div>
            <div>
              <div className="flex justify-between text-sm mb-1">
                <span>{copy("admin:auto.dashboard.pendingReview")}</span>
                <span className="text-muted-foreground">
                  {stats.pendingPlugins}
                </span>
              </div>
              <div className="h-2 bg-muted rounded-full overflow-hidden">
                <div
                  className="h-full bg-yellow-500 rounded-full"
                  style={{
                    width: `${stats.totalPlugins > 0 ? (stats.pendingPlugins / stats.totalPlugins) * 100 : 0}%`
                  }}
                />
              </div>
            </div>
            <div>
              <div className="flex justify-between text-sm mb-1">
                <span>{copy("admin:auto.reviewArchivePresentation.rejected")}</span>
                <span className="text-muted-foreground">
                  {stats.rejectedPlugins}
                </span>
              </div>
              <div className="h-2 bg-muted rounded-full overflow-hidden">
                <div
                  className="h-full bg-red-500 rounded-full"
                  style={{
                    width: `${stats.totalPlugins > 0 ? (stats.rejectedPlugins / stats.totalPlugins) * 100 : 0}%`
                  }}
                />
              </div>
            </div>
          </CardContent>
        </Card>
        )}
      </div>
    </div>
  );
}
