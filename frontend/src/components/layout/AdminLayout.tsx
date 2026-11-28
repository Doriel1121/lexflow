/**
 * components/layout/AdminLayout.tsx
 * =================================
 * Shell for all /admin/* pages.
 *
 * Auth + role enforcement is handled UPSTREAM by AdminOnlyGuard in App.tsx.
 * Uses the shared Sidebar, which is role-aware and shows only the admin nav
 * group for admin users.
 */

import { Suspense } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Sidebar } from './Sidebar';
import { AdminHeader } from './AdminHeader';
import { SkipToContent, useSidebarDrawer } from './Layout';
import { ErrorBoundary } from '../ErrorBoundary';
import { PageLoader } from '../PageLoader';
import { LegalFooterLinks } from '../LegalFooterLinks';

export function AdminLayout() {
  const { i18n } = useTranslation();
  const location = useLocation();
  const isRTL = i18n.language === 'he';
  const { open, openDrawer, closeDrawer } = useSidebarDrawer();

  return (
    <div className="flex min-h-screen bg-slate-50" dir={isRTL ? 'rtl' : 'ltr'} lang={i18n.language}>
      <SkipToContent />
      <Sidebar open={open} onClose={closeDrawer} />
      <div className="flex-1 flex flex-col min-h-screen min-w-0 lg:ps-60">
        <AdminHeader onMenuClick={openDrawer} />
        {/* Brand top bar — navy-to-gold gradient distinguishes admin context */}
        <div className="h-1 w-full bg-gradient-to-r from-primary-900 via-primary-700 to-secondary-500" />
        <main id="main-content" tabIndex={-1} className="flex-1 px-4 sm:px-6 lg:px-8 py-6 overflow-y-auto focus:outline-none">
          <div className="max-w-7xl mx-auto w-full">
            <ErrorBoundary key={location.pathname} variant="route">
              <Suspense fallback={<PageLoader />}>
                <Outlet />
              </Suspense>
            </ErrorBoundary>
          </div>
        </main>
        <footer className="px-4 sm:px-6 lg:px-8 py-3 border-t border-slate-200 bg-white">
          <LegalFooterLinks />
        </footer>
      </div>
    </div>
  );
}
