/**
 * SSO + MFA: when a user with MFA signs in via Google/Microsoft, the backend
 * redirects to `/auth/callback?mfa_token=<token>` (no session yet).
 *
 * `captureSsoMfaChallenge()` runs synchronously at app start (main.tsx),
 * before React renders or the auth bootstrap runs: it moves the one-time
 * token into memory and strips it from the address bar / history entry with
 * `history.replaceState`, so it never lingers in the URL, history or
 * Referer headers.
 */

export interface SsoMfaChallenge {
  mfaToken: string;
  methods: string[] | null;
}

export const SSO_CALLBACK_PATH = "/auth/callback";

let captured: SsoMfaChallenge | null = null;

export function captureSsoMfaChallenge(loc: Location = window.location, history: History = window.history): void {
  if (loc.pathname !== SSO_CALLBACK_PATH) return;
  const url = new URL(loc.href);
  const token = url.searchParams.get("mfa_token");
  if (!token) return;
  const methods = url.searchParams.get("methods");
  captured = {
    mfaToken: token,
    methods: methods ? methods.split(",").map((m) => m.trim()).filter(Boolean) : null,
  };
  url.searchParams.delete("mfa_token");
  url.searchParams.delete("methods");
  history.replaceState(history.state, "", `${url.pathname}${url.search}${url.hash}`);
}

/** The captured challenge, if any (non-destructive: safe under StrictMode). */
export function getSsoMfaChallenge(): SsoMfaChallenge | null {
  return captured;
}

/** Forget the challenge once it has been used or abandoned. */
export function clearSsoMfaChallenge(): void {
  captured = null;
}
