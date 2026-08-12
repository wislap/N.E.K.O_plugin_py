import { copy } from "../i18n/index.js";
import {
  Archive,
  BarChart3,
  ClipboardList,
  FileText,
  FolderTree,
  KeyRound,
  Layers3,
  LayoutDashboard,
  Package,
  Puzzle,
  Settings,
  Shield,
  Users
} from "lucide-react";
import { getAdminModules, type AdminModule } from "@/lib/adminModules";

const menuIcons = {
  dashboard: LayoutDashboard,
  pluginReview: Puzzle,
  reviewOverview: BarChart3,
  reviewWorkspace: ClipboardList,
  reviewArchive: Archive,
  plugins: Package,
  users: Users,
  permissions: Shield,
  settings: Settings,
  logs: FileText,
  categories: FolderTree,
  zones: Layers3,
  signatures: KeyRound
};

export type AdminMenuItem = Omit<AdminModule, "children"> & {
  icon: typeof LayoutDashboard;
  children?: AdminMenuItem[];
};

function withMenuIcons(modules: AdminModule[]): AdminMenuItem[] {
  return modules
    .filter((module) => module.visible !== false)
    .map((module) => ({
      ...module,
      icon: menuIcons[module.key as keyof typeof menuIcons] ?? LayoutDashboard,
      children: module.children ? withMenuIcons(module.children) : undefined
    }));
}

export function flattenAdminMenu(items: AdminMenuItem[]): AdminMenuItem[] {
  return items.flatMap((item) => [item, ...(item.children ? flattenAdminMenu(item.children) : [])]);
}

export function getAdminMenuItems() {
  return withMenuIcons(getAdminModules());
}

export function getFlatAdminMenuItems() {
  return flattenAdminMenu(getAdminMenuItems());
}

export function getAdminTitle(pathname: string) {
  return getFlatAdminMenuItems().find((item) => item.path === pathname)?.label ?? copy("admin:auto.adminSidebar.managementBackground");
}
