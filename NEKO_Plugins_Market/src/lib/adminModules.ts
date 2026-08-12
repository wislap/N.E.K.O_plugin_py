import { copy } from "../i18n/index.js";
export interface AdminModule {
  key: string;
  label: string;
  path: string;
  permission?: string;
  visible?: boolean;
  children?: AdminModule[];
}

export function getAdminModules(): AdminModule[] {
  return [
    { key: "dashboard", label: copy("admin:auto.adminModules.dashboard"), path: "/admin" },
    {
      key: "pluginReview",
      label: copy("admin:auto.adminModules.plugInReview"),
      path: "/admin/review/workspace",
      permission: "plugin:review",
      children: [
        { key: "reviewOverview", label: copy("admin:auto.adminModules.overview"), path: "/admin/review/overview", permission: "plugin:review" },
        { key: "reviewWorkspace", label: copy("admin:auto.adminModules.workspace"), path: "/admin/review/workspace", permission: "plugin:review" },
        { key: "reviewArchive", label: copy("admin:auto.adminModules.archive"), path: "/admin/review/archive", permission: "plugin:review" }
      ]
    },
    { key: "plugins", label: copy("admin:auto.adminModules.plugInManagement"), path: "/admin/plugins", permission: "plugin:manage" },
    { key: "users", label: copy("admin:auto.adminModules.userManagement"), path: "/admin/users", permission: "system:user" },
    { key: "permissions", label: copy("admin:auto.adminModules.permissionManagement"), path: "/admin/permissions", permission: "authorization:manage" },
    { key: "settings", label: copy("admin:auto.adminModules.systemSettings"), path: "/admin/settings", permission: "system:settings" },
    { key: "logs", label: copy("admin:auto.adminModules.logView"), path: "/admin/logs", permission: "system:logs" },
    { key: "categories", label: copy("admin:auto.adminModules.classificationManagement"), path: "/admin/categories", permission: "plugin:category" },
    { key: "zones", label: copy("admin:auto.adminModules.partitionManagement"), path: "/admin/zones", permission: "plugin:zone" },
    { key: "signatures", label: copy("admin:auto.adminModules.signatureManagement"), path: "/admin/signatures", permission: "plugin:signature" }
  ];
}
