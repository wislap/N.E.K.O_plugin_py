import { lazy, Suspense, useEffect, useLayoutEffect, useState, type ReactNode } from 'react';
import { HashRouter, Routes, Route, useLocation, Navigate } from 'react-router-dom';
import { ThemeProvider } from 'next-themes';
import { useTranslation } from 'react-i18next';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Header } from '@/components/Header';
import { Footer } from '@/components/Footer';
import { PageTransition } from '@/components/PageTransition';
import { AppDiagnostics } from '@/components/AppDiagnostics';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { Toaster } from '@/components/ui/sonner';
import { isMarketSessionChangeStorageKey } from '@/services/auth-session';
import { resetPublicCatalogForSession } from '@/services/public-catalog-queries';

const Home = lazy(() => import('@/pages/Home').then((module) => ({ default: module.Home })));
const Plugins = lazy(() => import('@/pages/Plugins').then((module) => ({ default: module.Plugins })));
const PluginDetail = lazy(() => import('@/pages/PluginDetail').then((module) => ({ default: module.PluginDetail })));
const Upload = lazy(() => import('@/pages/Upload').then((module) => ({ default: module.Upload })));
const Auth = lazy(() => import('@/pages/Auth').then((module) => ({ default: module.Auth })));
const OAuthCallback = lazy(() => import('@/pages/OAuthCallback').then((module) => ({ default: module.OAuthCallback })));
const LogoutComplete = lazy(() => import('@/pages/LogoutComplete').then((module) => ({ default: module.LogoutComplete })));
const MyPlugins = lazy(() => import('@/pages/MyPlugins').then((module) => ({ default: module.MyPlugins })));
const AuthorProfile = lazy(() => import('@/pages/AuthorProfile').then((module) => ({ default: module.AuthorProfile })));

const AdminApp = lazy(() => import('@/admin/AdminApp').then((module) => ({ default: module.AdminApp })));
const DeveloperApp = lazy(() => import('@/developer/DeveloperApp').then((module) => ({ default: module.DeveloperApp })));

function PageFallback() {
  return (
    <div className="mx-auto flex min-h-[60vh] w-full max-w-7xl flex-col gap-4 px-4 py-10 sm:px-6 lg:px-8">
      <div className="h-8 w-56 animate-pulse rounded-md bg-slate-800/80" />
      <div className="grid gap-4 md:grid-cols-3">
        {Array.from({ length: 6 }).map((_, index) => (
          <div key={index} className="h-32 animate-pulse rounded-xl border border-slate-800/70 bg-[#1A1A2E]" />
        ))}
      </div>
    </div>
  );
}

function withPublicTransition(element: ReactNode) {
  return <PageTransition>{element}</PageTransition>;
}

function resetWindowScroll() {
  const root = document.documentElement;
  const previousScrollBehavior = root.style.scrollBehavior;

  root.style.scrollBehavior = 'auto';
  window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
  root.style.scrollBehavior = previousScrollBehavior;
}

function ScrollToTop() {
  const location = useLocation();

  useLayoutEffect(() => {
    resetWindowScroll();
  }, [location.pathname]);

  return null;
}

function PublicRouteTree() {
  const location = useLocation();

  return (
    <>
      <Header />
      <Suspense fallback={<PageFallback />}>
        <Routes location={location}>
          <Route path="/" element={withPublicTransition(<Home />)} />
          <Route path="/plugins" element={withPublicTransition(<Plugins />)} />
          <Route path="/plugin/:id" element={withPublicTransition(<PluginDetail />)} />
          <Route path="/authors/:id" element={withPublicTransition(<AuthorProfile />)} />
          <Route path="/upload" element={withPublicTransition(<Upload />)} />
          <Route path="/my/plugins" element={<Navigate to="/developer/plugins" replace />} />
          <Route path="/login" element={withPublicTransition(<Auth />)} />
          <Route path="/register" element={withPublicTransition(<Auth />)} />
          <Route path="/oauth/callback" element={withPublicTransition(<OAuthCallback />)} />
          <Route path="/logout/complete" element={withPublicTransition(<LogoutComplete />)} />
        </Routes>
      </Suspense>
      <Footer />
    </>
  );
}

function PublicRoutes() {
  const [queryClient] = useState(() => new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 60_000,
        gcTime: 10 * 60_000,
        refetchOnWindowFocus: false,
        retry: 1,
      },
    },
  }));

  useEffect(() => {
    const resetCatalog = () => {
      void resetPublicCatalogForSession(queryClient);
    };
    const resetCatalogForStorageChange = (event: StorageEvent) => {
      if (isMarketSessionChangeStorageKey(event.key)) resetCatalog();
    };
    window.addEventListener('auth:changed', resetCatalog);
    window.addEventListener('storage', resetCatalogForStorageChange);
    return () => {
      window.removeEventListener('auth:changed', resetCatalog);
      window.removeEventListener('storage', resetCatalogForStorageChange);
    };
  }, [queryClient]);

  return (
    <QueryClientProvider client={queryClient}>
      <PublicRouteTree />
    </QueryClientProvider>
  );
}

function MainLayout() {
  const location = useLocation();
  const isAdminRoute = location.pathname.startsWith('/admin');
  const isDeveloperRoute = location.pathname.startsWith('/developer');

  if (isAdminRoute) {
    return <Suspense fallback={<PageFallback />}><AdminApp /></Suspense>;
  }
  if (isDeveloperRoute) {
    return <Suspense fallback={<PageFallback />}><DeveloperApp /></Suspense>;
  }
  return <PublicRoutes />;
}

function App() {
  useTranslation();
  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <HashRouter>
        <ErrorBoundary>
          <ScrollToTop />
          <AppDiagnostics />
          <div className="min-h-screen bg-background">
            <MainLayout />
          </div>
          <Toaster richColors closeButton position="top-right" />
        </ErrorBoundary>
      </HashRouter>
    </ThemeProvider>
  );
}

export default App;
