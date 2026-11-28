import { Suspense, useCallback, useEffect, useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Sidebar } from './Sidebar';
import { Header } from './Header';
import { ErrorBoundary } from '../ErrorBoundary';
import { PageLoader } from '../PageLoader';
import { LegalFooterLinks } from '../LegalFooterLinks';

/** Shared state for the collapsible (below `lg`) sidebar drawer. */
export function useSidebarDrawer() {
  const location = useLocation();
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [location.pathname]);
  const openDrawer = useCallback(() => setOpen(true), []);
  const closeDrawer = useCallback(() => setOpen(false), []);
  return { open, openDrawer, closeDrawer };
}

export function SkipToContent() {
  const { t } = useTranslation();
  return (
    <a
      href="#main-content"
      className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[60] focus:rounded-lg focus:bg-white focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-slate-900 focus:shadow-lg"
    >
      {t('nav.skipToContent')}
    </a>
  );
}

/**
 * Workspace pages fill the window on wide screens and scroll inside their own panes (a
 * queue beside a reading pane), so the page itself never scrolls. Below xl they stack and
 * scroll like any other page.
 */
const WORKSPACE_ROUTES = [/^\/email\/?$/];

export function Layout() {
  const { i18n } = useTranslation();
  const location = useLocation();
  const isRTL = i18n.language === 'he';
  const { open, openDrawer, closeDrawer } = useSidebarDrawer();
  const workspace = WORKSPACE_ROUTES.some((route) => route.test(location.pathname));

  return (
    // The shell is exactly the window: header and sidebar stay put, the content scrolls.
    <div className="h-screen overflow-hidden bg-slate-50 flex" dir={isRTL ? 'rtl' : 'ltr'} lang={i18n.language}>
      <SkipToContent />
      <Sidebar open={open} onClose={closeDrawer} />
      <div className="flex-1 flex flex-col h-screen min-w-0 lg:ps-60">
        <Header onMenuClick={openDrawer} />
        <main
          id="main-content"
          tabIndex={-1}
          className={
            workspace
              ? 'flex-1 min-h-0 flex flex-col overflow-y-auto xl:overflow-hidden px-4 sm:px-6 lg:px-8 py-5 focus:outline-none'
              : 'flex-1 min-h-0 flex flex-col overflow-y-auto focus:outline-none'
          }
        >
          <div className={workspace ? 'mx-auto w-full max-w-[1600px] xl:flex-1 xl:min-h-0' : 'flex-1 px-4 sm:px-6 lg:px-8 py-6'}>
            <div className={workspace ? 'h-full' : 'max-w-7xl mx-auto w-full'}>
              {/* Per-route boundary: resets on navigation. */}
              <ErrorBoundary key={location.pathname} variant="route">
                <Suspense fallback={<PageLoader />}>
                  <Outlet />
                </Suspense>
              </ErrorBoundary>
            </div>
          </div>
          {!workspace && (
            <footer className="px-4 sm:px-6 lg:px-8 py-3 border-t border-slate-200 bg-white">
              <LegalFooterLinks />
            </footer>
          )}
        </main>
      </div>
    </div>
  );
}
