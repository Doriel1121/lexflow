/**
 * Lets non-React code (the axios layer) navigate inside the SPA.
 *
 * `<NavigationBridge />` (rendered inside the router) registers react-router's
 * `navigate`; without it we fall back to a full page load. A full load would
 * also drop the in-memory access token, so client-side navigation is
 * preferred whenever the router is mounted.
 */

export type AppNavigator = (to: string, options?: { replace?: boolean }) => void;

let navigator: AppNavigator | null = null;

export function registerNavigator(fn: AppNavigator | null): void {
  navigator = fn;
}

/** True once the router has registered its navigate function. */
export function hasNavigator(): boolean {
  return navigator !== null;
}

export function appNavigate(to: string, options?: { replace?: boolean }): void {
  if (navigator) {
    navigator(to, options);
    return;
  }
  if (typeof window === "undefined") return;
  if (options?.replace) window.location.replace(to);
  else window.location.assign(to);
}

/** Current in-app location (path + query + hash). */
export function currentAppPath(): string {
  if (typeof window === "undefined") return "/";
  const { pathname, search, hash } = window.location;
  return `${pathname}${search}${hash}`;
}
