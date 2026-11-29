/**
 * App.tsx
 * =======
 * Route configuration with full RBAC enforcement. Every page is lazy-loaded
 * (route-level code splitting); heavy libraries such as tiptap (workflows)
 * and recharts (dashboards/analytics) only load with the pages that use them.
 *
 * Guard hierarchy:
 *
 *   /login, /register, /forgot-password, /reset-password,
 *   /auth/*, /terms, /privacy, /accessibility → public
 *   /security/mfa-setup     → authenticated, outside the shell (org-enforced MFA)
 *   /*                      → AuthGate (must be authenticated)
 *     /admin/*              → AdminOnlyGuard (role === 'admin' only)
 *       AdminLayout         → wraps all /admin pages
 *     /*                    → Layout (tenant shell)
 *       /clients, /cases, /documents, /email, /collections → TenantOnlyGuard
 *       /team, /settings/audit-logs, /settings/ai-usage     → RoleGuard(['org_admin'])
 *       /search, /settings, /                                → all authenticated users
 *   *                       → NotFoundPage
 */

import React, { lazy, Suspense, useEffect } from "react";
import { BrowserRouter, Routes, Route, Navigate, useLocation, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { QueryClientProvider } from "@tanstack/react-query";
import "./lib/i18n";
import { queryClient } from "./lib/queryClient";
import { registerNavigator } from "./lib/navigation";
import { buildMfaSetupRedirect, MFA_SETUP_PATH } from "./lib/mfa";

// ── Layout shells (eager: they frame every page) ──────────────────────────
import { Layout } from "./components/layout/Layout";
import { AdminLayout } from "./components/layout/AdminLayout";

// ── Guards ───────────────────────────────────────────────────────────────
import {
  RoleGuard,
  TenantOnlyGuard,
  AdminOnlyGuard,
} from "./components/guards/RoleGuard";

import { ErrorBoundary } from "./components/ErrorBoundary";
import { PageLoader } from "./components/PageLoader";

// ── Providers ────────────────────────────────────────────────────────────
import { AuthProvider, useAuth } from "./context/AuthContext";
import { WebSocketProvider } from "./context/WebSocketProvider";
import { NotificationProvider } from "./context/NotificationContext";
import { SnackbarProvider } from "./context/SnackbarContext";
import { ConfirmProvider } from "./context/ConfirmContext";

import { featureFlags } from "./lib/featureFlags";
import { normalizeRole } from "./lib/rbac";
import { buildLoginRedirect } from "./lib/redirect";

// ── Lazy pages ───────────────────────────────────────────────────────────
const Login = lazy(() => import("./pages/auth/Login"));
const Register = lazy(() => import("./pages/auth/Register"));
const ForgotPassword = lazy(() => import("./pages/auth/ForgotPassword"));
const ResetPassword = lazy(() => import("./pages/auth/ResetPassword"));
const OAuthCallback = lazy(() => import("./pages/auth/OAuthCallback"));
const AcceptInvite = lazy(() => import("./pages/auth/AcceptInvite"));
const MfaSetupRequired = lazy(() => import("./pages/security/MfaSetupRequired"));
const LegalPage = lazy(() => import("./pages/legal/LegalPage"));
const NotFoundPage = lazy(() => import("./pages/NotFoundPage"));

const Dashboard = lazy(() => import("./pages/dashboard/Dashboard"));
const EmailIntake = lazy(() => import("./pages/email/EmailIntake"));
const Documents = lazy(() => import("./pages/documents/Documents"));
const Cases = lazy(() => import("./pages/cases/Cases"));
const CaseDetailPage = lazy(() => import("./pages/CaseDetailPage"));
const DocumentViewer = lazy(() =>
  import("./components/documents/DocumentViewer").then((m) => ({ default: m.DocumentViewer })),
);
const Settings = lazy(() => import("./pages/settings/Settings"));
const OrgAuditLogs = lazy(() => import("./pages/settings/OrgAuditLogs"));
const OrgAIUsage = lazy(() => import("./pages/settings/ai-usage/OrgAIUsage"));
const TeamSettings = lazy(() => import("./pages/settings/TeamSettings"));
const SearchPage = lazy(() => import("./pages/SearchPage"));
const CollectionsList = lazy(() =>
  import("./pages/collections/CollectionsList").then((m) => ({ default: m.CollectionsList })),
);
const CollectionView = lazy(() =>
  import("./pages/collections/CollectionView").then((m) => ({ default: m.CollectionView })),
);
const ClientsPage = lazy(() =>
  import("./pages/clients/ClientsPage").then((m) => ({ default: m.ClientsPage })),
);
const CreateClientPage = lazy(() =>
  import("./pages/clients/CreateClientPage").then((m) => ({ default: m.CreateClientPage })),
);
const WorkflowWorkspace = lazy(() => import("./pages/workflows/WorkflowWorkspace"));

const AdminDashboard = lazy(() => import("./pages/admin/dashboard/AdminDashboard"));
const AdminOrganizations = lazy(() => import("./pages/admin/organizations/AdminOrganizations"));
const AdminUsers = lazy(() => import("./pages/admin/users/AdminUsers"));
const AdminAuditLogs = lazy(() => import("./pages/admin/audit/AdminAuditLogs"));
const AdminAIUsage = lazy(() => import("./pages/admin/ai-usage/AdminAIUsage"));

// ─── Auth gate ────────────────────────────────────────────────────────────

/**
 * Ensures the user is authenticated (otherwise → /login?next=<here>).
 * Routes System Admin directly to /admin so they never land on the tenant
 * shell by mistake.
 */
function AuthGate({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isLoading, user, mfaSetupRequired } = useAuth();
  const location = useLocation();
  const { t } = useTranslation();

  if (isLoading) return <PageLoader fullScreen label={t("common.loadingApp")} />;

  const here = `${location.pathname}${location.search}${location.hash}`;

  if (!isAuthenticated) {
    return <Navigate to={buildLoginRedirect(here)} replace />;
  }

  // The firm requires MFA and the user hasn't enabled it yet.
  if (mfaSetupRequired) {
    return <Navigate to={buildMfaSetupRedirect(here) ?? MFA_SETUP_PATH} replace />;
  }

  if (normalizeRole(user?.role) === "admin" && !location.pathname.startsWith("/admin")) {
    return <Navigate to="/admin" replace />;
  }

  return <>{children}</>;
}

/** Full-page MFA setup: authenticated, but outside the main layout and role routing. */
function MfaSetupGate({ children }: { children: React.ReactNode }) {
  const { isAuthenticated } = useAuth();
  const location = useLocation();
  if (!isAuthenticated) {
    return <Navigate to={buildLoginRedirect(`${location.pathname}${location.search}`)} replace />;
  }
  return <>{children}</>;
}

/** Registers react-router's navigate for non-React code (the axios layer). */
function NavigationBridge() {
  const navigate = useNavigate();
  useEffect(() => {
    registerNavigator((to, options) => navigate(to, options));
    return () => registerNavigator(null);
  }, [navigate]);
  return null;
}

const tenant = (element: React.ReactNode) => <TenantOnlyGuard>{element}</TenantOnlyGuard>;

// ─── Route tree ───────────────────────────────────────────────────────────

function AppRoutes() {
  const { t } = useTranslation();
  return (
    <Suspense fallback={<PageLoader fullScreen label={t("common.loadingApp")} />}>
      <Routes>
        {/* ── Public routes ─────────────────────────────────────────────── */}
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/auth/callback" element={<OAuthCallback />} />
        <Route path="/auth/accept-invite" element={<AcceptInvite />} />
        <Route path="/terms" element={<LegalPage doc="terms" />} />
        <Route path="/privacy" element={<LegalPage doc="privacy" />} />
        <Route path="/accessibility" element={<LegalPage doc="accessibility" />} />

        {/* ── Authenticated, outside the app shell ──────────────────────── */}
        <Route
          path={MFA_SETUP_PATH}
          element={
            <MfaSetupGate>
              <MfaSetupRequired />
            </MfaSetupGate>
          }
        />

        {/* ── System Admin routes ───────────────────────────────────────── */}
        <Route
          path="/admin"
          element={
            <AuthGate>
              <AdminOnlyGuard>
                <AdminLayout />
              </AdminOnlyGuard>
            </AuthGate>
          }
        >
          <Route index element={<AdminDashboard />} />
          <Route path="organizations" element={<AdminOrganizations />} />
          <Route path="users" element={<AdminUsers />} />
          <Route path="ai-usage" element={<AdminAIUsage />} />
          <Route path="audit-logs" element={<AdminAuditLogs />} />
        </Route>

        {/* ── Tenant routes ─────────────────────────────────────────────── */}
        <Route
          path="/"
          element={
            <AuthGate>
              {/* TenantOnlyGuard on the Layout level means admin
                  NEVER gets the tenant shell, even for allowed paths */}
              <TenantOnlyGuard>
                <Layout />
              </TenantOnlyGuard>
            </AuthGate>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="search" element={<SearchPage />} />
          <Route path="settings" element={<Settings />} />

          <Route path="cases" element={tenant(<Cases />)} />
          <Route path="cases/:id" element={tenant(<CaseDetailPage />)} />
          {featureFlags.legalWorkflows && (
            <Route
              path="cases/:caseId/workflows/:workflowId"
              element={tenant(<WorkflowWorkspace />)}
            />
          )}

          {/* Clients: the API serves them to everyone but viewers */}
          <Route
            path="clients"
            element={tenant(
              <RoleGuard allowed={["org_admin", "lawyer", "assistant"]} fallback="/">
                <ClientsPage />
              </RoleGuard>,
            )}
          />
          <Route
            path="clients/new"
            element={tenant(
              <RoleGuard allowed={["org_admin", "lawyer", "assistant"]} fallback="/">
                <CreateClientPage />
              </RoleGuard>,
            )}
          />

          <Route path="documents" element={tenant(<Documents />)} />
          <Route path="documents/:id" element={tenant(<DocumentViewer />)} />

          <Route path="email" element={tenant(<EmailIntake />)} />
          <Route path="collections" element={tenant(<CollectionsList />)} />
          <Route path="collections/:id" element={tenant(<CollectionView />)} />

          {/* ── Org Admin only ──────────────────────────────────────────── */}
          <Route
            path="team"
            element={
              <RoleGuard allowed={["org_admin"]} fallback="/">
                <TeamSettings />
              </RoleGuard>
            }
          />
          <Route
            path="settings/ai-usage"
            element={
              <RoleGuard allowed={["org_admin"]} fallback="/settings">
                <OrgAIUsage />
              </RoleGuard>
            }
          />
          <Route
            path="settings/audit-logs"
            element={
              <RoleGuard allowed={["org_admin"]} fallback="/settings">
                <OrgAuditLogs />
              </RoleGuard>
            }
          />
        </Route>

        {/* ── Catch-all ─────────────────────────────────────────────────── */}
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Suspense>
  );
}

// ─── Root ─────────────────────────────────────────────────────────────────

function App() {
  return (
    <ErrorBoundary variant="root">
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <WebSocketProvider>
            <NotificationProvider>
              <SnackbarProvider>
                <ConfirmProvider>
                  <BrowserRouter>
                    <NavigationBridge />
                    <AppRoutes />
                  </BrowserRouter>
                </ConfirmProvider>
              </SnackbarProvider>
            </NotificationProvider>
          </WebSocketProvider>
        </AuthProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}

export default App;
