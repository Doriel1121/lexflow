/**
 * Org-enforced MFA: any tenant API call may answer
 * `403 {"detail": "MFA_SETUP_REQUIRED"}` when the firm requires two-factor
 * authentication and the user hasn't enabled it yet.
 */
import { safeNextPath } from "./redirect";

export const MFA_SETUP_REQUIRED = "MFA_SETUP_REQUIRED";
export const MFA_SETUP_PATH = "/security/mfa-setup";

interface ErrorLike {
  response?: { status?: number; data?: unknown };
}

/** True for a `403 {"detail": "MFA_SETUP_REQUIRED"}` response (axios error or `{status, data}`). */
export function isMfaSetupRequiredResponse(status: number | undefined, data: unknown): boolean {
  if (status !== 403 || !data || typeof data !== "object") return false;
  return (data as { detail?: unknown }).detail === MFA_SETUP_REQUIRED;
}

export function isMfaSetupRequiredError(err: unknown): boolean {
  if (!err || typeof err !== "object") return false;
  const response = (err as ErrorLike).response;
  return isMfaSetupRequiredResponse(response?.status, response?.data);
}

/**
 * Where to send the user when MFA setup is required, or null when they are
 * already on the setup page (or on a public page that must not redirect).
 */
export function buildMfaSetupRedirect(currentPath: string): string | null {
  const pathOnly = currentPath.split(/[?#]/)[0];
  if (pathOnly === MFA_SETUP_PATH) return null;
  const next = safeNextPath(currentPath, "");
  const params = new URLSearchParams();
  if (next && next !== "/") params.set("next", next);
  const qs = params.toString();
  return qs ? `${MFA_SETUP_PATH}?${qs}` : MFA_SETUP_PATH;
}
