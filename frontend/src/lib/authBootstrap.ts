/**
 * App-start session bootstrap.
 *
 * The access token lives only in memory, so every page load exchanges the
 * httpOnly refresh cookie (path `/v1/auth`) for a new access token via
 * `POST /v1/auth/refresh`. A 401 (no / expired / revoked cookie) simply means
 * "logged out".
 */
import { clearAccessToken, purgeLegacyTokens } from "./authToken";
import { isRefreshRejected, refreshAccessToken } from "../services/api";

export type BootstrapResult =
  | { status: "authenticated"; token: string }
  | { status: "anonymous"; reason: "no_session" | "network" };

export interface BootstrapDeps {
  refresh: () => Promise<string>;
  purgeLegacy: () => void;
}

const defaultDeps: BootstrapDeps = {
  refresh: refreshAccessToken,
  purgeLegacy: () => purgeLegacyTokens(),
};

export async function bootstrapAuth(deps: Partial<BootstrapDeps> = {}): Promise<BootstrapResult> {
  const { refresh, purgeLegacy } = { ...defaultDeps, ...deps };
  // Migration: older builds kept the access token in localStorage.
  purgeLegacy();
  try {
    const token = await refresh();
    return { status: "authenticated", token };
  } catch (err) {
    clearAccessToken();
    return { status: "anonymous", reason: isRefreshRejected(err) ? "no_session" : "network" };
  }
}

let bootstrapPromise: Promise<BootstrapResult> | null = null;

/**
 * Runs the bootstrap once per page load. React StrictMode mounts effects
 * twice in development; the refresh cookie rotates on use, so the exchange
 * must happen exactly once.
 */
export function bootstrapAuthOnce(): Promise<BootstrapResult> {
  if (!bootstrapPromise) bootstrapPromise = bootstrapAuth();
  return bootstrapPromise;
}

/** Test helper. */
export function __resetBootstrapForTests(): void {
  bootstrapPromise = null;
}
