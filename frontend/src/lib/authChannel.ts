/**
 * Cross-tab auth events over `BroadcastChannel('lexflow-auth')`.
 *
 * Only a logout is propagated: every tab keeps its own in-memory access
 * token, so when one tab signs out the others must drop theirs too.
 * Browsers without BroadcastChannel simply don't get cross-tab logout.
 */

export const AUTH_CHANNEL_NAME = "lexflow-auth";

export type AuthBroadcastMessage = { type: "logout" };

let channel: BroadcastChannel | null | undefined;

function getChannel(): BroadcastChannel | null {
  if (channel !== undefined) return channel;
  try {
    channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(AUTH_CHANNEL_NAME) : null;
  } catch {
    channel = null;
  }
  return channel;
}

/** Tell the other tabs that this user signed out. */
export function broadcastLogout(): void {
  try {
    getChannel()?.postMessage({ type: "logout" } satisfies AuthBroadcastMessage);
  } catch {
    /* channel closed */
  }
}

/** Listen for auth events from other tabs; returns an unsubscribe function. */
export function onAuthBroadcast(handler: (message: AuthBroadcastMessage) => void): () => void {
  const ch = getChannel();
  if (!ch) return () => undefined;
  const listener = (event: MessageEvent) => {
    const data = event.data as Partial<AuthBroadcastMessage> | null;
    if (data && data.type === "logout") handler({ type: "logout" });
  };
  ch.addEventListener("message", listener);
  return () => ch.removeEventListener("message", listener);
}
