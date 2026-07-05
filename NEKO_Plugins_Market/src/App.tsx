import { lazy, Suspense, useLayoutEffect, type ReactNode } from 'react';
import { HashRouter, Routes, Route, useLocation } from 'react-router-dom';
import { AnimatePresence } from 'framer-motion';
import { Header } from '@/components/Header';
import { Footer } from '@/components/Footer';
import { PageTransition } from '@/components/PageTransition';
import { AppDiagnostics } from '@/components/AppDiagnostics';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { Toaster } from '@/components/ui/sonner';
import { Home } from '@/pages/Home';
import { Plugins } from '@/pages/Plugins';
import { PluginDetail } from '@/pages/PluginDetail';
import { Upload } from '@/pages/Upload';
import { Auth } from '@/pages/Auth';
import { OAuthCallback } from '@/pages/OAuthCallback';
import { LogoutComplete } from '@/pages/LogoutComplete';
import { MyPlugins } from '@/pages/MyPlugins';

const AdminApp = lazy(() => import('@/admin/AdminApp').then((module) => ({ default: module.AdminApp })));

function normalizeOAuthCallbackPath() {
  if (window.location.pathname === '/oauth/callback' && !window.location.hash) {
    window.location.replace(`${window.location.origin}/#/oauth/callback${window.location.search}`);
  }
}

function normalizeHashRoutePath() {
  if (window.location.pathname === '/' || window.location.hash) {
    return;
  }
  if (window.location.pathname === '/oauth/callback') {
    normalizeOAuthCallbackPath();
    return;
  }
  window.location.replace(`${window.location.origin}/#${window.location.pathname}${window.location.search}`);
}

normalizeHashRoutePath();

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
  }, [location.pathname, location.search]);

  return null;
}

function PublicRoutes() {
  const location = useLocation();

  return (
    <>
      <Header />
      <AnimatePresence mode="wait">
        <Routes location={location} key={location.pathname}>
          <Route path="/" element={withPublicTransition(<Home />)} />
          <Route path="/plugins" element={withPublicTransition(<Plugins />)} />
          <Route path="/plugin/:id" element={withPublicTransition(<PluginDetail />)} />
          <Route path="/upload" element={withPublicTransition(<Upload />)} />
          <Route path="/my/plugins" element={withPublicTransition(<MyPlugins />)} />
          <Route path="/login" element={withPublicTransition(<Auth />)} />
          <Route path="/register" element={withPublicTransition(<Auth />)} />
          <Route path="/oauth/callback" element={withPublicTransition(<OAuthCallback />)} />
          <Route path="/logout/complete" element={withPublicTransition(<LogoutComplete />)} />
        </Routes>
      </AnimatePresence>
      <Footer />
    </>
  );
}

function MainLayout() {
  const location = useLocation();
  const isAdminRoute = location.pathname.startsWith('/admin');

  return isAdminRoute
    ? <Suspense fallback={<PageFallback />}><AdminApp /></Suspense>
    : <PublicRoutes />;
}

function App() {
  return (
    <HashRouter>
      <ErrorBoundary>
        <ScrollToTop />
        <AppDiagnostics />
        <div className="min-h-screen bg-[#0F0F1A]">
          <MainLayout />
        </div>
        <Toaster richColors closeButton position="top-right" />
      </ErrorBoundary>
    </HashRouter>
  );
}

export default App;
