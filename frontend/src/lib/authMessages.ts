import type { TFunction } from "i18next";
import type { LoginError } from "./mfaLogin";

/** SSO error codes the backend can put in `/auth/callback?error=` / `/login?error=`. */
export const OAUTH_ERROR_CODES = [
  "no_linked_account",
  "email_not_verified",
  "invalid_state",
  "oauth_failed",
  "account_disabled",
  "mfa_expired",
] as const;

export function oauthErrorMessage(code: string | null | undefined, t: TFunction): string | null {
  if (!code) return null;
  if ((OAUTH_ERROR_CODES as readonly string[]).includes(code)) return t(`auth.oauthErrors.${code}`);
  return t("auth.oauthFailed");
}

/** Account-linking errors (`/settings?link_error=`). */
export const LINK_ERROR_CODES = ["already_linked_elsewhere", "invalid_state", "oauth_failed"] as const;

export function linkErrorMessage(code: string, t: TFunction): string {
  if ((LINK_ERROR_CODES as readonly string[]).includes(code)) return t(`connectedAccounts.errors.${code}`);
  return t("connectedAccounts.errors.oauth_failed");
}

export function loginErrorMessage(error: LoginError | null, t: TFunction, retryLeft: number | null): string | null {
  if (!error) return null;
  switch (error.kind) {
    case "invalid_credentials":
      return error.detail ?? t("auth.invalidCredentials");
    case "invalid_code":
      return t("auth.mfa.invalidCode");
    case "mfa_expired":
      return t("auth.oauthErrors.mfa_expired");
    case "rate_limited":
      if (error.retryAfter === null) return t("auth.tooManyAttemptsGeneric");
      // Countdown finished: the user may try again.
      return retryLeft && retryLeft > 0 ? t("auth.tooManyAttempts", { seconds: retryLeft }) : null;
    case "network":
      return t("auth.networkError");
    default:
      return error.detail ?? t("common.error");
  }
}
