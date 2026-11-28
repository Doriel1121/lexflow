import React, {
  createContext,
  useContext,
  useEffect,
  ReactNode,
  useCallback,
  useMemo,
  useRef,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { notificationsService } from "../services/notifications";
import websocketManager from "../services/websocketManager";
import { useAuth } from "./AuthContext";
import { queryKeys } from "../lib/queryClient";

export interface Notification {
  id: number;
  user_id: number;
  organization_id: number;
  type: string;
  title: string;
  message: string;
  link?: string;
  source_type?: string;
  source_id?: number;
  read: boolean;
  created_at: string;
}

interface NotificationContextProps {
  notifications: Notification[];
  unreadCount: number;
  loading: boolean;
  fetchNotifications: () => Promise<void>;
  markAsRead: (id: number) => Promise<void>;
  markAllAsRead: () => Promise<void>;
}

const NotificationContext = createContext<NotificationContextProps | undefined>(
  undefined,
);

/** Real-time progress frames that never create a stored notification. */
const TRANSIENT_WS_TYPES = new Set([
  "DOCUMENT_STATUS_UPDATE",
  "WORKFLOW_STATUS_UPDATE",
  "WORKFLOW_STEP_UPDATE",
  "DRAFT_UPDATED",
]);

const WS_REFRESH_DEBOUNCE_MS = 1000;
const NOTIFICATIONS_ROOT_KEY = ["notifications"] as const;
const EMPTY: Notification[] = [];

/**
 * Notification list + unread count, cached with TanStack Query and
 * invalidated by WebSocket events (debounced) and reconnects.
 */
export const NotificationProvider: React.FC<{ children: ReactNode }> = ({
  children,
}) => {
  const { isAuthenticated, mfaSetupRequired } = useAuth();
  const queryClient = useQueryClient();
  const enabled = isAuthenticated && !mfaSetupRequired;
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const listQuery = useQuery({
    queryKey: queryKeys.notifications,
    queryFn: () => notificationsService.getNotifications(),
    enabled,
  });
  const countQuery = useQuery({
    queryKey: queryKeys.notificationsUnread,
    queryFn: () => notificationsService.getUnreadCount(),
    enabled,
  });

  const fetchNotifications = useCallback(async () => {
    if (!enabled) return;
    await queryClient.invalidateQueries({ queryKey: NOTIFICATIONS_ROOT_KEY });
  }, [enabled, queryClient]);

  // Live updates: any stored-notification event (e.g. DOCUMENT_PROCESSED)
  // triggers one debounced refetch, so bursts collapse into a single call.
  // Catch up after a reconnect as well.
  useEffect(() => {
    if (!enabled) return;
    const scheduleRefresh = () => {
      if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = setTimeout(() => {
        refreshTimerRef.current = null;
        void fetchNotifications();
      }, WS_REFRESH_DEBOUNCE_MS);
    };
    const unsubMessage = websocketManager.onMessage((data) => {
      // Personal notifications are flagged `persisted: true`; org-wide
      // document events on the same socket are not bell items. Older
      // payloads without the flag fall back to the type-based rule.
      if (data.persisted === true || data.notification_id != null) {
        scheduleRefresh();
        return;
      }
      if (data.persisted === false || !data.type || TRANSIENT_WS_TYPES.has(data.type)) return;
      if ("case_id" in data) return; // org-wide channel event
      scheduleRefresh();
    });
    let wasConnected = websocketManager.isConnected();
    const unsubConn = websocketManager.onConnectionStateChange((connected) => {
      if (connected && !wasConnected) scheduleRefresh();
      wasConnected = connected;
    });
    return () => {
      unsubMessage();
      unsubConn();
      if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
    };
  }, [enabled, fetchNotifications]);

  const markAsRead = useCallback(
    async (id: number) => {
      try {
        await notificationsService.markAsRead(id);
        let wasUnread = false;
        queryClient.setQueryData<Notification[]>(queryKeys.notifications, (prev) =>
          prev?.map((n) => {
            if (n.id !== id) return n;
            wasUnread = !n.read;
            return { ...n, read: true };
          }),
        );
        if (wasUnread) {
          queryClient.setQueryData<number>(queryKeys.notificationsUnread, (prev) => Math.max(0, (prev ?? 0) - 1));
        }
      } catch (error) {
        console.error(`Failed to mark notification ${id} as read`, error);
      }
    },
    [queryClient],
  );

  const markAllAsRead = useCallback(async () => {
    try {
      await notificationsService.markAllAsRead();
      queryClient.setQueryData<Notification[]>(queryKeys.notifications, (prev) =>
        prev?.map((n) => ({ ...n, read: true })),
      );
      queryClient.setQueryData<number>(queryKeys.notificationsUnread, 0);
    } catch (error) {
      console.error("Failed to mark all notifications as read", error);
    }
  }, [queryClient]);

  const notifications = enabled ? listQuery.data ?? EMPTY : EMPTY;
  const unreadCount = enabled ? countQuery.data ?? 0 : 0;
  const loading = enabled && (listQuery.isLoading || countQuery.isLoading);

  const value = useMemo(
    () => ({
      notifications,
      unreadCount,
      loading,
      fetchNotifications,
      markAsRead,
      markAllAsRead,
    }),
    [notifications, unreadCount, loading, fetchNotifications, markAsRead, markAllAsRead],
  );

  return (
    <NotificationContext.Provider value={value}>
      {children}
    </NotificationContext.Provider>
  );
};

// eslint-disable-next-line react-refresh/only-export-components
export const useNotifications = () => {
  const context = useContext(NotificationContext);
  if (context === undefined) {
    throw new Error(
      "useNotifications must be used within a NotificationProvider",
    );
  }
  return context;
};
