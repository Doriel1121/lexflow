/**
 * In-memory access-token store — the single place that knows where the
 * access token lives.
 *
 * The token is never persisted (no localStorage/sessionStorage): a page load
 * obtains a fresh one from `POST /v1/auth/refresh` using the httpOnly refresh
 * cookie (see `lib/authBootstrap.ts`). Subscribers are notified on every
 * change so React state can follow the store.
 */

type Listener = (token: string | null) => void;

let accessToken: string | null = null;
const listeners = new Set<Listener>();

function emit(): void {
  for (const listener of [...listeners]) {
    try {
      listener(accessToken);
    } catch {
      /* a broken listener must not break the others */
    }
  }
}

export function getAccessToken(): string | null {
  return accessToken;
}

export function setAccessToken(token: string): void {
  if (!token) {
    clearAccessToken();
    return;
  }
  if (token === accessToken) return;
  accessToken = token;
  emit();
}

export function clearAccessToken(): void {
  if (accessToken === null) return;
  accessToken = null;
  emit();
}

/** Subscribe to token changes; returns an unsubscribe function. */
export function subscribeAccessToken(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Keys older builds wrote the access token to. */
export const LEGACY_TOKEN_KEYS = ["access_token", "token"] as const;

/** One-time migration: delete any access token an older build persisted. */
export function purgeLegacyTokens(storage?: Pick<Storage, "removeItem"> | null): void {
  let target = storage;
  if (target === undefined) {
    try {
      target = typeof window !== "undefined" ? window.localStorage : null;
    } catch {
      target = null; // storage blocked
    }
  }
  if (!target) return;
  for (const key of LEGACY_TOKEN_KEYS) {
    try {
      target.removeItem(key);
    } catch {
      /* storage unavailable */
    }
  }
}

/** Test helper: reset the store and drop all listeners. */
export function __resetAccessTokenStoreForTests(): void {
  accessToken = null;
  listeners.clear();
}
