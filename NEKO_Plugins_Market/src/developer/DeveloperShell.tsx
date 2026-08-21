import { useEffect, useState, type CSSProperties } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Sidebar,
  SidebarInset,
  SidebarProvider,
  SidebarRail,
  SidebarTrigger,
  useSidebar,
} from "@/components/ui/sidebar";
import { DeveloperSidebar } from "@/developer/DeveloperSidebar";
import { ThemeToggle } from "@/components/ThemeToggle";
import { LanguageSwitcher } from "@/components/LanguageSwitcher";
import { copy } from "@/i18n";
import { isDebugAuthEnabled } from "@/lib/debug";
import { getStoredAccessToken, isMarketSessionChangeStorageKey } from "@/services/auth-session";
import { authRoute, currentMarketPath } from "@/services/oauth";

function pageTitle(pathname: string) {
  if (pathname.startsWith("/developer/plugins")) {
    return copy("common:developerDashboard.pluginsNavigation");
  }
  if (pathname.startsWith("/developer/submissions")) {
    return copy("common:developerDashboard.submissionsNavigation");
  }
  return copy("common:developerDashboard.title");
}

function DeveloperTopbar() {
  const location = useLocation();
  const { isMobile, openMobile, state } = useSidebar();
  const toggleLabel = isMobile
    ? openMobile
      ? copy("common:developerDashboard.closeSidebar")
      : copy("common:developerDashboard.openSidebar")
    : state === "expanded"
      ? copy("common:developerDashboard.collapseSidebar")
      : copy("common:developerDashboard.expandSidebar");

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-border bg-background/90 px-4 backdrop-blur sm:px-6">
      <SidebarTrigger aria-label={toggleLabel} title={toggleLabel} className="size-9" />
      <div className="min-w-0 flex-1">
        <h1 className="truncate text-lg font-semibold">{pageTitle(location.pathname)}</h1>
      </div>
      <div className="flex items-center gap-2">
        <Button asChild size="sm" className="hidden sm:inline-flex">
          <Link to="/upload">
            <Plus className="mr-1.5 h-4 w-4" />
            {copy("common:developerDashboard.submitPlugin")}
          </Link>
        </Button>
        <ThemeToggle />
        <LanguageSwitcher compact />
      </div>
    </header>
  );
}

function DeveloperSidebarRail() {
  const { state } = useSidebar();
  const label = state === "expanded"
    ? copy("common:developerDashboard.collapseSidebar")
    : copy("common:developerDashboard.expandSidebar");
  return <SidebarRail aria-label={label} title={label} />;
}

export function DeveloperShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const [hasSession, setHasSession] = useState(
    () => Boolean(getStoredAccessToken()) || isDebugAuthEnabled,
  );

  useEffect(() => {
    const syncSession = () => {
      const active = Boolean(getStoredAccessToken()) || isDebugAuthEnabled;
      setHasSession(active);
      if (!active) {
        navigate(authRoute("login", currentMarketPath(location)), { replace: true });
      }
    };
    const storageSync = (event: StorageEvent) => {
      if (isMarketSessionChangeStorageKey(event.key)) syncSession();
    };
    syncSession();
    window.addEventListener("auth:changed", syncSession);
    window.addEventListener("storage", storageSync);
    return () => {
      window.removeEventListener("auth:changed", syncSession);
      window.removeEventListener("storage", storageSync);
    };
  }, [location, navigate]);

  if (!hasSession) return null;

  return (
    <SidebarProvider
      defaultOpen
      className="developer-shell"
      style={{
        "--sidebar-width": "15rem",
        "--sidebar-width-icon": "3.5rem",
      } as CSSProperties}
    >
      <Sidebar collapsible="icon">
        <DeveloperSidebar />
        <DeveloperSidebarRail />
      </Sidebar>
      <SidebarInset className="min-h-svh min-w-0 w-0">
        <DeveloperTopbar />
        <div className="flex-1 p-4 sm:p-6 lg:p-8">
          <Outlet />
        </div>
      </SidebarInset>
    </SidebarProvider>
  );
}
