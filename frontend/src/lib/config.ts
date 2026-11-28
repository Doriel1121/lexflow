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

/**
 * Store pages of the LexFlow Connector (Net HaMishpat) extension. Unset until it is
 * published — Settings then says the install link comes from the LexFlow team. Edge can
 * also install from the Chrome Web Store, so it falls back to the Chrome link.
 */
const chromeStoreUrl = (import.meta.env.VITE_CONNECTOR_CHROME_URL ?? "").trim();
export const CONNECTOR_STORE_URLS = {
  chrome: chromeStoreUrl,
  edge: (import.meta.env.VITE_CONNECTOR_EDGE_URL ?? "").trim() || chromeStoreUrl,
};
