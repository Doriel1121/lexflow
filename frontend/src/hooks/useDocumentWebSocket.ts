import { useEffect, useRef, useState } from "react";
import websocketManager, { WebSocketMessage } from "../services/websocketManager";

/**
 * Hook for using the global WebSocket connection.
 * Does NOT create/destroy the connection - that's handled globally.
 * The latest `onMessage` callback is always used, but the subscription is
 * made once, so callers don't need to memoize it.
 */
export const useDocumentWebSocket = (
  onMessage?: (data: WebSocketMessage) => void,
) => {
  const [isConnected, setIsConnected] = useState(
    websocketManager.isConnected(),
  );
  const callbackRef = useRef(onMessage);
  callbackRef.current = onMessage;
  const hasCallback = Boolean(onMessage);

  useEffect(() => websocketManager.onConnectionStateChange(setIsConnected), []);

  useEffect(() => {
    if (!hasCallback) return;
    return websocketManager.onMessage((data) => callbackRef.current?.(data));
  }, [hasCallback]);

  return { isConnected };
};
