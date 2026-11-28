import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';
import { API_BASE_URL } from '../lib/config';
import { clearAccessToken, getAccessToken, setAccessToken } from '../lib/authToken';
import { buildLoginRedirect } from '../lib/redirect';
import { buildMfaSetupRedirect, isMfaSetupRequiredResponse } from '../lib/mfa';
import { appNavigate, currentAppPath, hasNavigator } from '../lib/navigation';

export { API_BASE_URL };

declare module 'axios' {
  interface AxiosRequestConfig {
    /** Do not attempt a silent token refresh / session-expired redirect on 401. */
    skipAuthRefresh?: boolean;
  }
}

type RetriableConfig = InternalAxiosRequestConfig & { _retry?: boolean };

const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor: attach the in-memory access token.
api.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

/** Pages that must never bounce to /login on a 401. */
const PUBLIC_PATH_PREFIXES = [
  '/login',
  '/register',
  '/forgot-password',
  '/reset-password',
  '/auth/',
  '/terms',
  '/privacy',
  '/accessibility',
];

export function isOnPublicPage(path: string = window.location.pathname): boolean {
  return PUBLIC_PATH_PREFIXES.some((p) => path === p || path.startsWith(p));
}

let sessionExpiredHandled = false;

/**
 * Refresh failed: the session is gone. Clear local state and send the user to
 * /login with a localized "session expired" notice and a `next` back-link.
 */
export function handleSessionExpired(): void {
  clearAccessToken();
  if (sessionExpiredHandled || isOnPublicPage()) return;
  sessionExpiredHandled = true;
  window.location.assign(buildLoginRedirect(currentAppPath(), { reason: 'expired' }));
}

const MFA_REDIRECT_DEBOUNCE_MS = 2000;
let lastMfaRedirectAt = 0;

/**
 * The firm requires MFA and this user hasn't enabled it: route to the
 * full-page setup screen (`/security/mfa-setup?next=<here>`), once per burst.
 *
 * Only client-side navigation is used. Before the router mounts (during the
 * auth bootstrap) AuthContext/AuthGate handle the redirect instead; a full
 * page load would just restart the bootstrap.
 */
export function handleMfaSetupRequired(): void {
  if (!hasNavigator() || isOnPublicPage()) return;
  const target = buildMfaSetupRedirect(currentAppPath());
  if (!target) return; // already on the setup page
  const now = Date.now();
  if (now - lastMfaRedirectAt < MFA_REDIRECT_DEBOUNCE_MS) return;
  lastMfaRedirectAt = now;
  appNavigate(target, { replace: true });
}

const REFRESH_LOCK_NAME = 'lexflow-auth-refresh';

/**
 * Serialize refresh calls across tabs (Web Locks API). The refresh cookie
 * rotates on every use and reuse is treated as theft, so two tabs must never
 * present the same cookie concurrently. Falls back to no lock.
 */
function withCrossTabRefreshLock<T>(fn: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== 'undefined' && 'locks' in navigator ? navigator.locks : undefined;
  if (locks && typeof locks.request === 'function') {
    return locks.request(REFRESH_LOCK_NAME, fn) as Promise<T>;
  }
  return fn();
}

let refreshInFlight: Promise<string> | null = null;

/**
 * Calls POST /v1/auth/refresh with the httpOnly cookie and stores the new
 * access token in memory. Concurrent callers share one request (single
 * flight), so a burst of 401s, the app bootstrap and the Ask AI stream never
 * rotate the cookie twice.
 */
export function refreshAccessToken(): Promise<string> {
  if (!refreshInFlight) {
    refreshInFlight = withCrossTabRefreshLock(async () => {
      const response = await axios.post<{ access_token?: string; token_type?: string }>(
        `${API_BASE_URL}/v1/auth/refresh`,
        {},
        { withCredentials: true },
      );
      const newToken = response.data?.access_token;
      if (!newToken) throw new Error('Refresh response did not include an access token');
      setAccessToken(newToken);
      return newToken;
    }).finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

/** True when the refresh endpoint rejected the cookie (as opposed to a network failure). */
export function isRefreshRejected(err: unknown): boolean {
  if (axios.isAxiosError(err)) {
    const status = err.response?.status;
    return status === 400 || status === 401 || status === 403;
  }
  // A 2xx without a token is also a rejection; network errors are not.
  return err instanceof Error && !(err instanceof TypeError);
}

const AUTH_ENDPOINTS = ['/auth/login', '/auth/refresh', '/auth/logout', '/auth/mfa/verify'];

const isAuthEndpoint = (url: string | undefined) => !!url && AUTH_ENDPOINTS.some((p) => url.includes(p));

// Response interceptor: MFA enforcement, silent token refresh, session expiry.
api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as RetriableConfig | undefined;
    const status = error.response?.status;

    if (isMfaSetupRequiredResponse(status, error.response?.data)) {
      handleMfaSetupRequired();
      return Promise.reject(error);
    }

    if (
      status !== 401 ||
      !originalRequest ||
      originalRequest._retry ||
      originalRequest.skipAuthRefresh ||
      isAuthEndpoint(originalRequest.url)
    ) {
      return Promise.reject(error);
    }

    originalRequest._retry = true;
    try {
      // Concurrent 401s share the same in-flight refresh.
      const newToken = await refreshAccessToken();
      originalRequest.headers.Authorization = `Bearer ${newToken}`;
      return api(originalRequest);
    } catch (refreshError) {
      if (isRefreshRejected(refreshError)) handleSessionExpired();
      return Promise.reject(error);
    }
  },
);

/** Test helper: reset module-level redirect guards. */
export function __resetApiStateForTests(): void {
  sessionExpiredHandled = false;
  lastMfaRedirectAt = 0;
  refreshInFlight = null;
}

export default api;
