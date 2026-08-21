import { BarChart3, BookOpen, ClipboardCheck, LayoutDashboard, Package, Store } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import {
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";
import { copy, docsUrl } from "@/i18n";

const primaryItems = [
  {
    path: "/developer",
    label: () => copy("common:developerDashboard.overview"),
    icon: LayoutDashboard,
    exact: true,
  },
  {
    path: "/developer/plugins",
    label: () => copy("common:developerDashboard.pluginsNavigation"),
    icon: Package,
    exact: false,
  },
  {
    path: "/developer/submissions",
    label: () => copy("common:developerDashboard.submissionsNavigation"),
    icon: ClipboardCheck,
    exact: false,
  },
  {
    path: "/developer/analytics",
    label: () => copy("common:developerDashboard.analyticsNavigation"),
    icon: BarChart3,
    exact: false,
  },
] as const;

export function DeveloperSidebar() {
  const location = useLocation();
  const { isMobile, setOpenMobile } = useSidebar();
  const closeMobileSidebar = () => {
    if (isMobile) setOpenMobile(false);
  };

  return (
    <>
      <SidebarHeader className="border-b border-sidebar-border p-3">
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild size="lg" tooltip={copy("common:developerDashboard.centerTitle")}>
              <Link to="/developer" onClick={closeMobileSidebar}>
                <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary font-bold text-primary-foreground">
                  N
                </span>
                <span className="min-w-0 leading-tight">
                  <span className="block truncate font-semibold">N.E.K.O.</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {copy("common:developerDashboard.centerTitle")}
                  </span>
                </span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent>
        <SidebarGroup>
          {/* Removed SidebarGroupLabel to avoid duplication with header */}
          <SidebarGroupContent>
            <nav aria-label={copy("common:developerDashboard.primaryNavigation")}>
              <SidebarMenu>
                {primaryItems.map((item) => {
                  const active = item.exact
                    ? location.pathname === item.path
                    : location.pathname.startsWith(item.path);
                  return (
                    <SidebarMenuItem key={item.path}>
                      <SidebarMenuButton asChild isActive={active} tooltip={item.label()}>
                        <Link to={item.path} onClick={closeMobileSidebar}>
                          <item.icon />
                          <span>{item.label()}</span>
                        </Link>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  );
                })}
              </SidebarMenu>
            </nav>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>

      <SidebarFooter className="border-t border-sidebar-border">
        <SidebarGroup className="p-0">
          <SidebarGroupLabel>{copy("common:developerDashboard.quickLinks")}</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton asChild tooltip={copy("common:developerDashboard.backToMarket")}>
                  <Link to="/plugins" onClick={closeMobileSidebar}>
                    <Store />
                    <span>{copy("common:developerDashboard.backToMarket")}</span>
                  </Link>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton asChild tooltip={copy("common:developerDashboard.developerDocs")}>
                  <a href={docsUrl()} target="_blank" rel="noopener noreferrer" onClick={closeMobileSidebar}>
                    <BookOpen />
                    <span>{copy("common:developerDashboard.developerDocs")}</span>
                  </a>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarFooter>
    </>
  );
}
