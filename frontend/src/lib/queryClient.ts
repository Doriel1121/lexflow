import { QueryClient } from "@tanstack/react-query";
import { getHttpStatus } from "./apiError";

/**
 * Shared TanStack Query client. Used for the small, cache-friendly reads
 * (MFA status, linked identities, SSO providers, deadline summary,
 * notifications); the large legacy pages still fetch imperatively.
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      // Don't retry client errors (401/403/404/422…); retry transient ones once.
      retry: (failureCount, error) => {
        const status = getHttpStatus(error);
        if (status !== undefined && status >= 400 && status < 500) return false;
        return failureCount < 1;
      },
    },
    mutations: {
      retry: false,
    },
  },
});

/** Query keys in one place so invalidation stays consistent. */
export const queryKeys = {
  authProviders: ["auth", "providers"] as const,
  identities: ["auth", "identities"] as const,
  mfaStatus: ["auth", "mfa", "status"] as const,
  organization: (orgId: number | undefined) => ["organization", orgId] as const,
  deadlineSummary: ["deadlines", "summary"] as const,
  deadlineList: (params: unknown) => ["deadlines", "list", params] as const,
  notifications: ["notifications", "list"] as const,
  notificationsUnread: ["notifications", "unread-count"] as const,
};
