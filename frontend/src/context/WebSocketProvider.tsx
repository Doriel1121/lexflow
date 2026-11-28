import React, { useEffect } from "react";
import { useAuth } from "./AuthContext";
import websocketManager from "../services/websocketManager";

/**
 * Opens the global WebSocket connection while the user is authenticated and
 * closes it (without reconnecting) on logout. The connection persists across
 * page navigation.
 */
export const WebSocketProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const { isAuthenticated, mfaSetupRequired } = useAuth();
  // Until org-enforced MFA is set up, tenant endpoints (incl. the WS ticket) answer 403.
  const active = isAuthenticated && !mfaSetupRequired;

  useEffect(() => {
    if (active) {
      websocketManager.connect();
    } else {
      websocketManager.disconnect();
    }
  }, [active]);

  return <>{children}</>;
};
