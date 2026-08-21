import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { Search, Github, Menu, X, LogOut, Package, Upload, ShieldCheck, Bell, Settings, LayoutDashboard } from 'lucide-react';
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { ThemeToggle } from '@/components/ThemeToggle';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';
import { authApi } from '@/services/auth';
import {
  clearMarketSession,
  clearStoredCurrentUser,
  broadcastCurrentUserChanged,
  getStoredAccessToken,
  isMarketSessionChangeStorageKey,
  shouldClearStoredCredentials,
  storeCurrentUser
} from '@/services/auth-session';
import { authAccountUrl, authRoute, currentMarketPath, revokeMarketAuthorization } from '@/services/oauth';
import { notificationsApi } from '@/services/notifications';
import type { CurrentUser as ApiUser, Notification } from '@/services/types';
import { adminApi, hasAnyAdminAccess } from '@/services/adminApi';
import { logError, reportError } from '@/lib/error-reporting';
import {
  notificationStateAfterDismiss,
  stopNotificationDismissEvent
} from '@/lib/notification-dismissal';
import {
  beginPluginSearchNavigation,
  observePluginSearchNavigation,
  pluginRouteSearchQuery,
  pluginSearchSubmitTarget,
  updatePluginListSearchParams,
} from '@/lib/plugin-list-state';
import projectNekoChineseLogo from '@/assets/brand/project-neko-zh.png';
import projectNekoEnglishLogo from '@/assets/brand/project-neko-en.png';
import { copy, currentLocale, docsUrl } from '@/i18n';
import { COMMUNITY_URL } from '@/lib/project-links';

const AUTH_CHECK_TIMEOUT_MS = 5000;

export function Header() {
  const [isScrolled, setIsScrolled] = useState(false);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [currentUser, setCurrentUser] = useState<ApiUser | null>(null);
  const [isAuthChecking, setIsAuthChecking] = useState(() => Boolean(getStoredAccessToken()));
  const [canAccessAdmin, setCanAccessAdmin] = useState(false);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const prefersReducedMotion = useReducedMotion();
  const navigate = useNavigate();
  const location = useLocation();
  const routeSearchQuery = pluginRouteSearchQuery(location.pathname, location.search);
  const visibleSearchQuery = routeSearchQuery ?? searchQuery;
  const searchHistorySession = useRef({
    editing: false,
    expectedLocation: null as string | null,
  });
  const currentSearchLocation = `${location.pathname}${location.search}`;

  useEffect(() => {
    searchHistorySession.current = observePluginSearchNavigation(
      searchHistorySession.current,
      currentSearchLocation,
    );
  }, [currentSearchLocation]);

  useEffect(() => {
    const handleScroll = () => {
      setIsScrolled(window.scrollY > 50);
    };
    window.addEventListener('scroll', handleScroll);
    return () => window.removeEventListener('scroll', handleScroll);
  }, []);

  useEffect(() => {
    if (!isMobileMenuOpen) {
      return;
    }

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setIsMobileMenuOpen(false);
      }
    };

    const handleResize = () => {
      if (window.innerWidth >= 1280) {
        setIsMobileMenuOpen(false);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('resize', handleResize);

    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('resize', handleResize);
    };
  }, [isMobileMenuOpen]);

  useEffect(() => {
    let isMounted = true;

    async function fetchNotifications(options: { includeList?: boolean } = {}) {
      if (!currentUser) {
        setNotifications([]);
        setUnreadCount(0);
        return;
      }

      try {
        const includeList = options.includeList ?? notifications.length > 0;
        const [items, unread] = await Promise.all([
          includeList ? notificationsApi.list(8) : Promise.resolve(null),
          notificationsApi.unreadCount()
        ]);
        if (isMounted) {
          if (items) {
            setNotifications(items);
          }
          setUnreadCount(unread.count);
        }
      } catch (error) {
        logError(error, {
          title: copy('common:diagnostics.notificationLoadFailed'),
          severity: 'warn',
          context: {
            module: 'header',
            action: 'fetchNotifications'
          }
        });
        if (isMounted) {
          setNotifications([]);
          setUnreadCount(0);
        }
      }
    }

    const fetchUnreadIfVisible = () => {
      if (document.visibilityState === 'visible') {
        void fetchNotifications();
      }
    };
    const fetchAllNotifications = () => {
      if (document.visibilityState === 'visible') {
        void fetchNotifications({ includeList: true });
      }
    };

    fetchUnreadIfVisible();
    const timer = window.setInterval(fetchUnreadIfVisible, 90000);
    window.addEventListener('notifications:changed', fetchAllNotifications);
    document.addEventListener('visibilitychange', fetchUnreadIfVisible);

    return () => {
      isMounted = false;
      window.clearInterval(timer);
      window.removeEventListener('notifications:changed', fetchAllNotifications);
      document.removeEventListener('visibilitychange', fetchUnreadIfVisible);
    };
  }, [currentUser, notifications.length]);

  useEffect(() => {
    let isMounted = true;
    let syncVersion = 0;

    async function syncUser() {
      const version = ++syncVersion;
      const token = getStoredAccessToken();
      if (!token) {
        if (isMounted) {
          setIsAuthChecking(false);
          setCurrentUser(null);
          setCanAccessAdmin(false);
          setNotifications([]);
          setUnreadCount(0);
        }
        return;
      }

      setIsAuthChecking(true);
      const timeout = window.setTimeout(() => {
        if (isMounted && version === syncVersion) {
          setIsAuthChecking(false);
        }
      }, AUTH_CHECK_TIMEOUT_MS);

      try {
        const [user, permissions] = await Promise.all([
          authApi.getCurrentUser(),
          adminApi.getMyPermissions().catch(() => null)
        ]);
        if (isMounted && version === syncVersion) {
          window.clearTimeout(timeout);
          setIsAuthChecking(false);
          setCurrentUser(user);
          setCanAccessAdmin(hasAnyAdminAccess(permissions));
          storeCurrentUser(user);
          broadcastCurrentUserChanged();
        }
      } catch (error) {
        logError(error, {
          title: copy('common:diagnostics.sessionSyncFailed'),
          severity: 'warn',
          context: {
            module: 'header',
            action: 'syncUser'
          }
        });
        if (isMounted && version === syncVersion) {
          window.clearTimeout(timeout);
          setIsAuthChecking(false);
          if (shouldClearStoredCredentials(error)) {
            setCurrentUser(null);
            setCanAccessAdmin(false);
            clearStoredCurrentUser();
            broadcastCurrentUserChanged();
            clearMarketSession({ notify: false });
          }
        }
      }
    }

    syncUser();
    const syncStoredSession = (event: StorageEvent) => {
      if (isMarketSessionChangeStorageKey(event.key)) {
        void syncUser();
      }
    };
    window.addEventListener('auth:changed', syncUser);
    window.addEventListener('storage', syncStoredSession);

    return () => {
      isMounted = false;
      window.removeEventListener('auth:changed', syncUser);
      window.removeEventListener('storage', syncStoredSession);
    };
  }, []);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const target = pluginSearchSubmitTarget(
      location.pathname,
      visibleSearchQuery,
    );
    if (target) {
      setIsMobileMenuOpen(false);
      navigate(target);
    } else if (routeSearchQuery !== null) {
      setIsMobileMenuOpen(false);
    }
  };

  const handleSearchChange = (value: string) => {
    if (routeSearchQuery === null) {
      setSearchQuery(value);
      return;
    }
    const params = updatePluginListSearchParams(
      new URLSearchParams(location.search),
      { search: value },
    );
    const nextSearch = params.toString();
    const targetLocation = `${location.pathname}${nextSearch ? `?${nextSearch}` : ''}`;
    const navigation = beginPluginSearchNavigation(
      searchHistorySession.current,
      currentSearchLocation,
      targetLocation,
    );
    searchHistorySession.current = navigation.session;
    if (!navigation.changed) {
      return;
    }
    navigate(
      { pathname: location.pathname, search: nextSearch },
      { replace: navigation.replace },
    );
  };

  const navLinks = [
    { label: copy('common:navigation.plugins'), href: '/plugins' },
    { label: copy('common:navigation.upload'), href: '/upload' },
    { label: copy('common:navigation.community'), href: COMMUNITY_URL, external: true },
    { label: copy('common:navigation.documentation'), href: docsUrl(), external: true },
  ];
  const authedNavLinks = currentUser
    ? [
        ...navLinks.slice(0, 2),
        { label: copy('common:navigation.myPlugins'), href: '/my/plugins' },
        ...navLinks.slice(2),
      ]
    : navLinks;

  const logout = async () => {
    try {
      await authApi.logout();
    } catch (error) {
      logError(error, {
        title: copy('common:diagnostics.disconnectSyncFailed'),
        severity: 'warn',
        context: {
          module: 'header',
          action: 'disconnectAuthorization'
        }
      });
    }
    navigate('/', { replace: true });
    await revokeMarketAuthorization();
    setCurrentUser(null);
    setNotifications([]);
    setUnreadCount(0);
  };

  const openNotification = async (notification: Notification) => {
    if (!notification.is_read) {
      try {
        await notificationsApi.markRead(notification.id);
      } catch (error) {
        logError(error, {
          title: copy('common:diagnostics.markNotificationReadFailed'),
          severity: 'warn',
          context: {
            module: 'header',
            action: 'markNotificationRead',
            notificationId: notification.id
          }
        });
      }
      setUnreadCount((count) => Math.max(0, count - 1));
      setNotifications((items) =>
        items.map((item) =>
          item.id === notification.id ? { ...item, is_read: true } : item
        )
      );
    }

    if (notification.target_url) {
      navigate(notification.target_url);
    }
  };

  const dismissNotification = async (notification: Notification) => {
    try {
      await notificationsApi.dismiss(notification.id);
      setNotifications((items) => (
        notificationStateAfterDismiss(items, 0, notification.id).notifications
      ));
      setUnreadCount((count) => (
        notificationStateAfterDismiss([notification], count, notification.id).unreadCount
      ));
      window.dispatchEvent(new Event('notifications:changed'));
    } catch (error) {
      reportError(error, {
        title: copy('common:diagnostics.dismissNotificationFailed'),
        userMessage: copy('common:diagnostics.dismissNotificationRetry'),
        context: {
          module: 'header',
          action: 'dismissNotification',
          notificationId: notification.id
        }
      });
    }
  };

  const markAllNotificationsRead = async () => {
    try {
      await notificationsApi.markAllRead();
      setUnreadCount(0);
      setNotifications((items) => items.map((item) => ({ ...item, is_read: true })));
    } catch (error) {
      reportError(error, {
        title: copy('common:diagnostics.markAllNotificationsReadFailed'),
        context: {
          module: 'header',
          action: 'markAllNotificationsRead'
        }
      });
    }
  };

  const userLabel = currentUser?.display_name || currentUser?.username;
  const userInitial = userLabel?.slice(0, 1).toUpperCase() || 'U';
  const showAuthChecking = isAuthChecking && !currentUser;
  const closeMobileMenu = () => setIsMobileMenuOpen(false);
  const authNextPath = currentMarketPath(location);
  const loginPath = authRoute('login', authNextPath);
  const projectNekoLogo = currentLocale() === 'en-US'
    ? projectNekoEnglishLogo
    : projectNekoChineseLogo;
  const drawerTransition = prefersReducedMotion
    ? { duration: 0.01 }
    : { type: 'spring' as const, stiffness: 360, damping: 36 };
  const drawerExitTransition = prefersReducedMotion
    ? { duration: 0.01 }
    : { duration: 0.2, ease: 'easeIn' as const };
  const overlayTransition = prefersReducedMotion
    ? { duration: 0.01 }
    : { duration: 0.2, ease: 'easeOut' as const };

  const mobileMenuPortal = typeof document === 'undefined'
    ? null
    : createPortal(
      <AnimatePresence>
        {isMobileMenuOpen && (
          <>
            <motion.div
              aria-hidden="true"
              className="fixed inset-0 z-[90] bg-black/75 backdrop-blur-md xl:hidden"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={overlayTransition}
              onClick={closeMobileMenu}
            />
            <motion.aside
              id="mobile-navigation"
              role="dialog"
              aria-modal="true"
              aria-labelledby="mobile-navigation-title"
              className="fixed inset-y-0 right-0 z-[100] flex w-full flex-col overflow-y-auto overscroll-contain border-l border-white/10 bg-[#10101D]/95 text-slate-200 shadow-2xl shadow-black/60 backdrop-blur-2xl xl:hidden sm:max-w-sm"
              initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, x: '100%' }}
              animate={{ opacity: 1, x: 0 }}
              exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, x: '100%' }}
              transition={isMobileMenuOpen ? drawerTransition : drawerExitTransition}
            >
              <div className="flex h-16 shrink-0 items-center justify-between border-b border-white/10 px-4">
                <Link
                  to="/"
                  onClick={closeMobileMenu}
                  className="flex min-w-0 items-center transition-opacity hover:opacity-90"
                  aria-label={copy('common:brand.homeLabel')}
                >
                  <img
                    id="mobile-navigation-title"
                    src={projectNekoLogo}
                    alt={copy('common:brand.logoAlt')}
                    className="h-7 w-auto max-w-[12rem]"
                  />
                </Link>
                <button
                  type="button"
                  autoFocus
                  aria-label={copy('common:header.closeMenu')}
                  className="grid h-10 w-10 place-items-center rounded-lg border border-white/10 bg-white/5 text-slate-300 transition-colors hover:border-primary/40 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
                  onClick={closeMobileMenu}
                >
                  <X className="h-5 w-5" />
                </button>
              </div>

              <div className="flex flex-1 flex-col gap-5 px-4 py-5">
                {currentUser && (
                  <div className="flex min-w-0 items-center gap-3 rounded-lg border border-white/10 bg-white/[0.04] p-3">
                    <Avatar className="h-10 w-10 shrink-0">
                      <AvatarImage src={currentUser.avatar_url ?? undefined} alt={userLabel} />
                      <AvatarFallback className="bg-primary text-primary-foreground">
                        {userInitial}
                      </AvatarFallback>
                    </Avatar>
                    <div className="min-w-0">
                      <div className="truncate text-sm font-semibold text-white">{userLabel}</div>
                      <div className="truncate text-xs text-slate-400">{currentUser.email}</div>
                    </div>
                  </div>
                )}

                <form onSubmit={handleSearch}>
                  <div className="relative">
                    <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                    <Input
                      type="text"
                      placeholder={copy('common:header.searchPlaceholder')}
                      value={visibleSearchQuery}
                      onChange={(e) => handleSearchChange(e.target.value)}
                      className="h-12 w-full rounded-xl border-slate-700 bg-[#1A1A2E] pl-10 pr-4 text-slate-200 placeholder:text-slate-500 focus:border-ring focus:ring-ring/20"
                    />
                  </div>
                </form>

                <div className="flex items-center justify-between rounded-xl border border-border bg-background/70 px-4 py-2">
                  <span className="text-sm font-medium text-foreground">{copy('common:header.appearance')}</span>
                  <div className="flex items-center gap-2">
                    <LanguageSwitcher />
                    <ThemeToggle />
                  </div>
                </div>

                <nav className="flex flex-col gap-1">
                  {authedNavLinks.map((link) => (
                    link.external ? (
                      <a
                        key={link.label}
                        href={link.href}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={closeMobileMenu}
                        className="rounded-lg px-4 py-3 text-sm font-medium text-slate-300 transition-colors hover:bg-white/5 hover:text-white"
                      >
                        {link.label}
                      </a>
                    ) : (
                      <Link
                        key={link.label}
                        to={link.href}
                        onClick={closeMobileMenu}
                        className="rounded-lg px-4 py-3 text-sm font-medium text-slate-300 transition-colors hover:bg-white/5 hover:text-white"
                      >
                        {link.label}
                      </Link>
                    )
                  ))}
                  <a
                    href="https://github.com/Project-N-E-K-O/N.E.K.O"
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={closeMobileMenu}
                    className="flex items-center gap-2 rounded-lg px-4 py-3 text-sm font-medium text-slate-300 transition-colors hover:bg-white/5 hover:text-white"
                  >
                    <Github className="h-4 w-4" />
                    GitHub
                  </a>
                </nav>

                <div className="mt-auto border-t border-white/10 pt-4">
                  {currentUser ? (
                    <div className="flex flex-col gap-1">
                      <Link
                        to="/developer"
                        onClick={closeMobileMenu}
                        className="flex items-center gap-2 rounded-lg px-4 py-3 text-sm font-medium text-slate-300 transition-colors hover:bg-white/5 hover:text-white"
                      >
                        <LayoutDashboard className="h-4 w-4" />
                        {copy('common:navigation.developerDashboard')}
                      </Link>
                      {canAccessAdmin && (
                        <Link
                          to="/admin"
                          onClick={closeMobileMenu}
                          className="flex items-center gap-2 rounded-lg px-4 py-3 text-sm font-medium text-primary transition-colors hover:bg-primary/10 hover:text-primary"
                        >
                          <ShieldCheck className="h-4 w-4" />
                          {copy('common:navigation.admin')}
                        </Link>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          closeMobileMenu();
                          window.location.assign(authAccountUrl());
                        }}
                        className="flex w-full items-center gap-2 rounded-lg px-4 py-3 text-left text-sm font-medium text-slate-300 transition-colors hover:bg-white/5 hover:text-white"
                      >
                        <Settings className="h-4 w-4" />
                        {copy('common:navigation.accountSettings')}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          closeMobileMenu();
                          void logout();
                        }}
                        className="flex w-full items-center gap-2 rounded-lg px-4 py-3 text-left text-sm font-medium text-slate-300 transition-colors hover:bg-white/5 hover:text-white"
                      >
                        <LogOut className="h-4 w-4" />
                        {copy('common:navigation.disconnect')}
                      </button>
                    </div>
                  ) : showAuthChecking ? (
                    <div className="grid gap-2">
                      <button
                        type="button"
                        disabled
                        className="cursor-not-allowed rounded-lg border border-white/10 bg-white/5 px-3 py-3 text-center text-sm font-medium text-slate-400"
                      >
                        {copy('common:navigation.loginInProgress')}
                      </button>
                    </div>
                  ) : (
                    <div className="grid gap-2">
                      <Link
                        to={loginPath}
                        onClick={closeMobileMenu}
                        className="rounded-lg bg-primary px-3 py-3 text-center text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90"
                      >
                        {copy('common:navigation.login')}
                      </Link>
                    </div>
                  )}
                </div>
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>,
      document.body
    );

  return (
    <>
      <header
        className={`fixed top-0 left-0 right-0 z-50 transition-all duration-300 ${
          isScrolled || isMobileMenuOpen
            ? 'bg-background/90 backdrop-blur-lg shadow-lg'
            : 'bg-background/85 backdrop-blur-lg dark:bg-transparent dark:backdrop-blur-none'
        }`}
      >
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex items-center justify-between h-16">
            {/* Logo */}
            <Link
              to="/"
              className="flex shrink-0 items-center transition-[filter,opacity] hover:opacity-90 hover:drop-shadow-[0_0_14px_rgba(64,197,241,0.34)]"
              aria-label={copy('common:brand.homeLabel')}
            >
              <img
                src={projectNekoLogo}
                alt={copy('common:brand.logoAlt')}
                className="h-8 w-auto sm:h-9"
              />
            </Link>

            {/* Desktop Search */}
            <form onSubmit={handleSearch} className="mx-8 hidden min-w-0 max-w-md flex-1 xl:flex">
              <div className="relative w-full">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
                <Input
                  type="text"
                  placeholder={copy('common:header.searchPlaceholder')}
                  value={visibleSearchQuery}
                  onChange={(e) => handleSearchChange(e.target.value)}
                  className="w-full pl-10 pr-4 py-2 bg-[#1A1A2E] border-slate-700 text-slate-200 placeholder:text-slate-500 focus:border-ring focus:ring-ring/20 rounded-full"
                />
              </div>
            </form>

            {/* Desktop Navigation */}
            <nav className="hidden shrink-0 items-center gap-1 xl:flex">
              {navLinks.map((link) => (
                link.external ? (
                  <a
                    key={link.label}
                    href={link.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="px-4 py-2 text-sm font-medium text-slate-300 hover:text-white transition-colors rounded-lg hover:bg-white/5"
                  >
                    {link.label}
                  </a>
                ) : (
                  <Link
                    key={link.label}
                    to={link.href}
                    className="px-4 py-2 text-sm font-medium text-slate-300 hover:text-white transition-colors rounded-lg hover:bg-white/5"
                  >
                    {link.label}
                  </Link>
                )
              ))}
              <div className="ml-2 flex items-center gap-2 border-l border-border/70 pl-3">
                <a
                  href="https://github.com/Project-N-E-K-O/N.E.K.O"
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="GitHub"
                  title="GitHub"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-full border border-border bg-background/70 text-foreground transition-colors hover:bg-muted"
                >
                  <Github className="h-4 w-4" />
                </a>
                <ThemeToggle />
                <LanguageSwitcher compact />
                {currentUser ? (
                  <div className="ml-1 flex items-center gap-2 border-l border-border/70 pl-3">
                  <Link
                    to="/my/plugins"
                    aria-label={copy('common:navigation.myPlugins')}
                    title={copy('common:navigation.myPlugins')}
                    className="grid h-9 w-9 shrink-0 place-items-center rounded-full border border-border bg-background/70 text-foreground transition-colors hover:border-primary/40 hover:bg-muted focus:outline-none focus:ring-2 focus:ring-primary/40"
                  >
                    <Package className="h-4 w-4" />
                  </Link>
                  <DropdownMenu modal={false} onOpenChange={(open) => {
                    if (open) {
                      window.dispatchEvent(new Event('notifications:changed'));
                    }
                  }}>
                    <DropdownMenuTrigger asChild>
                      <button
                        type="button"
                        className="relative grid h-9 w-9 shrink-0 place-items-center rounded-full border border-border bg-background/70 p-0 text-foreground transition-colors hover:border-primary/40 hover:bg-muted focus:outline-none focus:ring-2 focus:ring-primary/40"
                        aria-label={copy('common:header.openNotifications')}
                        title={copy('common:header.notifications')}
                      >
                        <Bell className="h-4 w-4" />
                        {unreadCount > 0 && (
                          <span className="absolute -right-1 -top-1 min-w-5 rounded-full bg-primary px-1.5 text-center text-[10px] font-bold leading-5 text-primary-foreground">
                            {unreadCount > 99 ? '99+' : unreadCount}
                          </span>
                        )}
                      </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent
                      align="end"
                      sideOffset={10}
                      className="w-80 border-slate-800 bg-[#111827]/95 p-2 text-slate-200 shadow-2xl shadow-black/40 backdrop-blur-xl"
                    >
                      <DropdownMenuLabel className="flex items-center justify-between px-3 py-2">
                        <span>{copy('common:header.notifications')}</span>
                        {unreadCount > 0 && (
                          <button
                            type="button"
                            onClick={markAllNotificationsRead}
                            className="text-xs font-normal text-primary hover:text-primary/80"
                          >
                            {copy('common:header.markAllRead')}
                          </button>
                        )}
                      </DropdownMenuLabel>
                      <DropdownMenuSeparator className="bg-slate-800" />
                      {notifications.length === 0 ? (
                        <div className="px-3 py-8 text-center text-sm text-slate-500">
                          {copy('common:header.emptyNotifications')}
                        </div>
                      ) : (
                        notifications.map((notification) => (
                          <DropdownMenuItem
                            key={notification.id}
                            className="group cursor-pointer items-start rounded-lg px-3 py-3 text-slate-300 focus:bg-white/10 focus:text-white"
                            onClick={() => openNotification(notification)}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex items-start gap-2">
                                <div className="flex min-w-0 flex-1 items-center gap-2">
                                  {!notification.is_read && (
                                    <span className="h-2 w-2 shrink-0 rounded-full bg-primary" />
                                  )}
                                  <span className="truncate text-sm font-medium text-white">
                                    {notification.title}
                                  </span>
                                </div>
                                <button
                                  type="button"
                                  aria-label={copy('common:header.dismissNotificationNamed', { title: notification.title })}
                                  title={copy('common:header.dismissNotification')}
                                  className="grid h-7 w-7 shrink-0 place-items-center rounded-md text-slate-500 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
                                  onPointerDown={(event) => {
                                    stopNotificationDismissEvent(event);
                                  }}
                                  onClick={(event) => {
                                    stopNotificationDismissEvent(event);
                                    void dismissNotification(notification);
                                  }}
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              </div>
                              {notification.content && (
                                <p className="mt-1 line-clamp-2 text-xs leading-5 text-slate-400">
                                  {notification.content}
                                </p>
                              )}
                            </div>
                          </DropdownMenuItem>
                        ))
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>

                  <DropdownMenu modal={false}>
                    <DropdownMenuTrigger asChild>
                      <button
                        type="button"
                        className="flex h-9 items-center gap-2 rounded-full border border-border bg-background/70 p-0.5 pr-3 text-sm text-foreground transition-colors hover:border-primary/40 hover:bg-muted focus:outline-none focus:ring-2 focus:ring-primary/40"
                        aria-label={copy('common:header.openUserMenu')}
                      >
                        <Avatar className="h-8 w-8">
                          <AvatarImage src={currentUser.avatar_url ?? undefined} alt={userLabel} />
                          <AvatarFallback className="bg-primary text-primary-foreground text-sm">
                            {userInitial}
                          </AvatarFallback>
                        </Avatar>
                        <span className="hidden max-w-28 truncate 2xl:inline">{userLabel}</span>
                      </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent
                      align="end"
                      sideOffset={10}
                      className="w-64 border-slate-800 bg-[#111827]/95 p-2 text-slate-200 shadow-2xl shadow-black/40 backdrop-blur-xl"
                    >
                    <DropdownMenuLabel className="px-3 py-2">
                      <div className="flex items-center gap-3">
                        <Avatar className="h-10 w-10">
                          <AvatarImage src={currentUser.avatar_url ?? undefined} alt={userLabel} />
                          <AvatarFallback className="bg-primary text-primary-foreground">
                            {userInitial}
                          </AvatarFallback>
                        </Avatar>
                        <div className="min-w-0">
                          <div className="truncate text-sm font-semibold text-white">{userLabel}</div>
                          <div className="truncate text-xs font-normal text-slate-400">{currentUser.email}</div>
                        </div>
                      </div>
                    </DropdownMenuLabel>
                    <DropdownMenuSeparator className="bg-slate-800" />
                    <DropdownMenuItem
                      className="cursor-pointer rounded-lg px-3 py-2 text-slate-300 focus:bg-white/10 focus:text-white"
                      onClick={() => navigate('/developer')}
                    >
                      <LayoutDashboard className="h-4 w-4" />
                      {copy('common:navigation.developerDashboard')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      className="cursor-pointer rounded-lg px-3 py-2 text-slate-300 focus:bg-white/10 focus:text-white"
                      onClick={() => navigate('/my/plugins')}
                    >
                      <Package className="h-4 w-4" />
                      {copy('common:navigation.myPlugins')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      className="cursor-pointer rounded-lg px-3 py-2 text-slate-300 focus:bg-white/10 focus:text-white"
                      onClick={() => navigate('/upload')}
                    >
                      <Upload className="h-4 w-4" />
                      {copy('common:footer.uploadPlugin')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      className="cursor-pointer rounded-lg px-3 py-2 text-slate-300 focus:bg-white/10 focus:text-white"
                      onClick={() => window.location.assign(authAccountUrl())}
                    >
                      <Settings className="h-4 w-4" />
                      {copy('common:navigation.accountSettings')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      className="cursor-pointer rounded-lg px-3 py-2 text-slate-300 focus:bg-white/10 focus:text-white"
                      onClick={logout}
                    >
                      <LogOut className="h-4 w-4" />
                      {copy('common:navigation.disconnect')}
                    </DropdownMenuItem>
                    {canAccessAdmin && (
                      <>
                        <DropdownMenuSeparator className="bg-slate-800" />
                        <DropdownMenuItem
                          className="cursor-pointer rounded-lg border border-primary/20 bg-primary/10 px-3 py-2 text-primary focus:bg-primary/20 focus:text-primary"
                          onClick={() => navigate('/admin')}
                        >
                          <ShieldCheck className="h-4 w-4" />
                          {copy('common:navigation.admin')}
                        </DropdownMenuItem>
                      </>
                    )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                  </div>
                ) : showAuthChecking ? (
                  <div className="flex items-center gap-2">
                    <Button
                      disabled
                      className="h-9 cursor-not-allowed rounded-full border border-border bg-background/70 px-4 text-muted-foreground opacity-100 hover:bg-background/70"
                    >
                      {copy('common:navigation.loginInProgress')}
                    </Button>
                  </div>
                ) : (
                  <div className="flex items-center gap-2">
                    <Link to={loginPath}>
                      <Button className="h-9 rounded-full bg-primary px-4 text-primary-foreground hover:bg-primary/90">
                        {copy('common:navigation.login')}
                      </Button>
                    </Link>
                  </div>
                )}
              </div>
            </nav>

            {/* Mobile Menu Button */}
            <button
              type="button"
              id="mobile-menu-trigger"
              aria-label={isMobileMenuOpen
                ? copy('common:header.closeMenu')
                : copy('common:header.openMenu')}
              aria-controls="mobile-navigation"
              aria-expanded={isMobileMenuOpen}
              className="relative grid h-10 w-10 place-items-center rounded-lg border border-white/10 bg-white/5 text-slate-300 transition-colors hover:border-primary/40 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/50 xl:hidden"
              onClick={() => setIsMobileMenuOpen((open) => !open)}
            >
              <AnimatePresence initial={false} mode="wait">
                <motion.span
                  key={isMobileMenuOpen ? 'close' : 'open'}
                  initial={prefersReducedMotion ? false : { opacity: 0, rotate: -20, scale: 0.85 }}
                  animate={{ opacity: 1, rotate: 0, scale: 1 }}
                  exit={prefersReducedMotion ? undefined : { opacity: 0, rotate: 20, scale: 0.85 }}
                  transition={{ duration: prefersReducedMotion ? 0.01 : 0.16 }}
                  className="absolute"
                >
                  {isMobileMenuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
                </motion.span>
              </AnimatePresence>
            </button>
          </div>
        </div>
      </header>
      {mobileMenuPortal}
    </>
  );
}
