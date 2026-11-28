/**
 * context/AuthContext.tsx
 * =======================
 *   - `user.role` is always a canonical lowercase AppRole (normalizeRole()
 *     is applied at the API boundary).
 *   - `isSystemAdmin` / `isTenantUser` helpers.
 *   - `logout()` revokes the httpOnly refresh cookie server-side first and
 *     tells the other tabs (BroadcastChannel 'lexflow-auth').
 *   - The access token lives in memory only (lib/authToken). On app start
 *     the provider exchanges the refresh cookie for a token (lib/authBootstrap)
 *     and shows a neutral splash meanwhile; a 401 there means "logged out".
 *   - `mfaSetupRequired`: the firm enforces MFA and the user hasn't set it up.
 *   - The context value is memoized so consumers only re-render on change.
 */

import React, { createContext, useContext, useState, useEffect, useCallback, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import api, { API_BASE_URL, isOnPublicPage } from '../services/api';
import { clearAccessToken, setAccessToken, subscribeAccessToken } from '../lib/authToken';
import { bootstrapAuthOnce } from '../lib/authBootstrap';
import { broadcastLogout, onAuthBroadcast } from '../lib/authChannel';
import { isMfaSetupRequiredError } from '../lib/mfa';
import { queryClient } from '../lib/queryClient';
import { normalizeRole, AppRole, isSystemAdmin, isTenantUser } from '../lib/rbac';
import { PageLoader } from '../components/PageLoader';

export interface User {
  id: number;
  name: string;
  email: string;
  /** Always a canonical lowercase role — never 'ADMIN', 'ORG_ADMIN', etc. */
  role: AppRole;
  is_superuser?: boolean;
  organization?: {
    id: number;
    name: string;
    slug: string;
  };
}

interface AuthContextType {
  isAuthenticated: boolean;
  user: User | null;
  /** True only for role === 'admin' (system-level administrator). */
  isSystemAdmin: boolean;
  /** True for org_admin, lawyer, assistant, viewer — any tenant user. */
  isTenantUser: boolean;
  /**
   * The firm requires two-factor authentication and this user hasn't enabled
   * it yet: AuthGate routes to /security/mfa-setup until they do.
   */
  mfaSetupRequired: boolean;
  login: (provider: string) => void;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  /** Store a freshly issued access token (login / MFA verify / register) and load the user. */
  completeLogin: (accessToken: string) => Promise<void>;
  /** True while the app-start session bootstrap is running. */
  isLoading: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

function goToLoginPage(): void {
  if (!isOnPublicPage()) window.location.assign('/login');
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation();
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [mfaSetupRequired, setMfaSetupRequired] = useState(false);
  const [isLoading, setIsLoading] = useState(true);

  const resetLocalSession = useCallback(() => {
    clearAccessToken();
    queryClient.clear();
    setUser(null);
    setMfaSetupRequired(false);
    setIsAuthenticated(false);
  }, []);

  const fetchUserInfo = useCallback(async () => {
    try {
      const response = await api.get('/v1/users/me');
      const userData = response.data;

      setUser({
        id: userData.id,
        name: userData.full_name || userData.email,
        email: userData.email,
        role: normalizeRole(userData.role),
        is_superuser: userData.is_superuser || false,
        organization: userData.organization || undefined,
      });
      setMfaSetupRequired(false);
      setIsAuthenticated(true);
    } catch (error) {
      if (isMfaSetupRequiredError(error)) {
        // Signed in, but the firm requires MFA first; only the setup page
        // is reachable until it's enabled.
        setUser(null);
        setMfaSetupRequired(true);
        setIsAuthenticated(true);
        return;
      }
      console.error('Failed to fetch user info:', error);
      resetLocalSession();
    }
  }, [resetLocalSession]);

  // App start: exchange the refresh cookie for an in-memory access token.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const result = await bootstrapAuthOnce();
      if (cancelled) return; // StrictMode re-run picks up the same promise
      if (result.status === 'authenticated') await fetchUserInfo();
      if (!cancelled) setIsLoading(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [fetchUserInfo]);

  // The token can be cleared outside React (session expiry in the axios layer).
  useEffect(
    () =>
      subscribeAccessToken((token) => {
        if (token === null) {
          setIsAuthenticated(false);
          setUser(null);
          setMfaSetupRequired(false);
        }
      }),
    [],
  );

  // Another tab signed out: drop our in-memory session too.
  useEffect(
    () =>
      onAuthBroadcast((message) => {
        if (message.type !== 'logout') return;
        resetLocalSession();
        goToLoginPage();
      }),
    [resetLocalSession],
  );

  const refreshUser = useCallback(async () => {
    await fetchUserInfo();
  }, [fetchUserInfo]);

  const completeLogin = useCallback(
    async (accessToken: string) => {
      queryClient.clear();
      setAccessToken(accessToken);
      await fetchUserInfo();
    },
    [fetchUserInfo],
  );

  const login = useCallback((provider: string) => {
    window.location.href = `${API_BASE_URL}/v1/auth/login/${encodeURIComponent(provider)}`;
  }, []);

  const logout = useCallback(async () => {
    try {
      // Revoke the refresh cookie server-side. Errors are ignored: local
      // state is cleared regardless.
      await api.post('/v1/auth/logout', {}, { withCredentials: true, skipAuthRefresh: true });
    } catch {
      /* ignore */
    }
    resetLocalSession();
    broadcastLogout();
    window.location.href = '/login';
  }, [resetLocalSession]);

  const value = useMemo<AuthContextType>(
    () => ({
      isAuthenticated,
      user,
      isSystemAdmin: isSystemAdmin(user?.role),
      isTenantUser: isTenantUser(user?.role),
      mfaSetupRequired,
      login,
      logout,
      refreshUser,
      completeLogin,
      isLoading,
    }),
    [isAuthenticated, user, mfaSetupRequired, login, logout, refreshUser, completeLogin, isLoading],
  );

  return (
    <AuthContext.Provider value={value}>
      {isLoading ? <PageLoader fullScreen label={t('common.loadingApp')} /> : children}
    </AuthContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
