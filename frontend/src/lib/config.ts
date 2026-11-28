/**
 * Central runtime configuration.
 *
 * VITE_API_BASE_URL is REQUIRED for production builds (vite.config.ts fails
 * `vite build` without it). In local development it may be left unset, in
 * which case requests are relative to the dev server and proxied to the
 * backend by Vite (see `server.proxy` in vite.config.ts).
 *
 * Never add a hard-coded fallback host here.
 */

const rawApiBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim();

/** API origin without a trailing slash, or "" for same-origin requests. */
export const API_BASE_URL = rawApiBase.replace(/\/+$/, "");

/** WebSocket origin derived from the API origin (http→ws, https→wss). */
export function getWsBaseUrl(): string {
  const base =
    API_BASE_URL ||
    (typeof window !== "undefined" ? window.location.origin : "");
  return base.replace(/^http(s?):\/\//i, (_match, secure: string) =>
    secure ? "wss://" : "ws://",
  );
}
