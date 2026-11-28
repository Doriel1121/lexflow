/**
 * Sign-in state machine with the optional MFA step (pure; no React/IO).
 *
 *   credentials ──SUBMIT──▶ (request)
 *        ▲   ├─ SESSION ───────────────▶ done
 *        │   ├─ MFA_REQUIRED ──────────▶ mfa
 *        │   └─ FAILED (401/429/…) ────▶ credentials + error
 *        │
 *       mfa ──SUBMIT──▶ (POST /v1/auth/mfa/verify)
 *        │   ├─ SESSION ───────────────▶ done
 *        │   ├─ FAILED 400 / EXPIRED ──▶ credentials + "mfa_expired" (token is single-use, 5 min)
 *        │   └─ FAILED 401/422/429 ────▶ mfa + error
 *        └── RESTART ──────────────────▶ credentials
 *
 * The same machine drives the SSO callback (`/auth/callback?mfa_token=…`),
 * which starts directly in the `mfa` step.
 */

export type MfaMethod = "totp" | "recovery_code";

/** The backend's mfa_token lifetime. */
export const MFA_TOKEN_TTL_MS = 5 * 60 * 1000;

export type LoginError =
  | { kind: "invalid_credentials"; detail?: string }
  | { kind: "invalid_code"; detail?: string }
  | { kind: "mfa_expired" }
  | { kind: "rate_limited"; retryAfter: number | null }
  | { kind: "network" }
  | { kind: "unknown"; detail?: string };

export interface LoginState {
  step: "credentials" | "mfa" | "done";
  submitting: boolean;
  mfaToken: string | null;
  methods: MfaMethod[];
  method: MfaMethod;
  /** Epoch ms after which the mfa_token is no longer accepted. */
  expiresAt: number | null;
  error: LoginError | null;
}

export type LoginAction =
  | { type: "SUBMIT" }
  | { type: "SESSION" }
  | { type: "MFA_REQUIRED"; mfaToken: string; methods?: readonly string[] | null; now: number }
  | { type: "FAILED"; status?: number; detail?: string; retryAfter?: number | null }
  | { type: "SWITCH_METHOD"; method?: MfaMethod }
  | { type: "EXPIRED" }
  | { type: "RESTART"; error?: LoginError | null };

export const initialLoginState: LoginState = {
  step: "credentials",
  submitting: false,
  mfaToken: null,
  methods: [],
  method: "totp",
  expiresAt: null,
  error: null,
};

const KNOWN_METHODS: MfaMethod[] = ["totp", "recovery_code"];

function parseMethods(methods: readonly string[] | null | undefined): MfaMethod[] {
  const known = (methods ?? []).filter((m): m is MfaMethod => KNOWN_METHODS.includes(m as MfaMethod));
  return known.length ? Array.from(new Set(known)) : [...KNOWN_METHODS];
}

/** Initial state for an MFA challenge that didn't start on the login form (SSO callback). */
export function mfaChallengeState(mfaToken: string, methods: readonly string[] | null | undefined, now: number): LoginState {
  return loginReducer(initialLoginState, { type: "MFA_REQUIRED", mfaToken, methods, now });
}

function credentialsError(status: number | undefined, detail: string | undefined, retryAfter: number | null | undefined): LoginError {
  if (status === undefined) return { kind: "network" };
  if (status === 429) return { kind: "rate_limited", retryAfter: retryAfter ?? null };
  if (status === 400 || status === 401 || status === 403 || status === 422) {
    return { kind: "invalid_credentials", detail };
  }
  return { kind: "unknown", detail };
}

export function loginReducer(state: LoginState, action: LoginAction): LoginState {
  switch (action.type) {
    case "SUBMIT":
      if (state.step === "done") return state;
      return { ...state, submitting: true, error: null };

    case "SESSION":
      return { ...initialLoginState, step: "done" };

    case "MFA_REQUIRED": {
      const methods = parseMethods(action.methods);
      return {
        step: "mfa",
        submitting: false,
        mfaToken: action.mfaToken,
        methods,
        method: methods.includes("totp") ? "totp" : methods[0],
        expiresAt: action.now + MFA_TOKEN_TTL_MS,
        error: null,
      };
    }

    case "FAILED": {
      if (state.step === "mfa") {
        if (action.status === 400) {
          // The mfa_token expired or was already used: start over.
          return { ...initialLoginState, error: { kind: "mfa_expired" } };
        }
        if (action.status === 429) {
          return { ...state, submitting: false, error: { kind: "rate_limited", retryAfter: action.retryAfter ?? null } };
        }
        if (action.status === 401 || action.status === 422) {
          return { ...state, submitting: false, error: { kind: "invalid_code", detail: action.detail } };
        }
        if (action.status === undefined) return { ...state, submitting: false, error: { kind: "network" } };
        return { ...state, submitting: false, error: { kind: "unknown", detail: action.detail } };
      }
      return {
        ...state,
        step: "credentials",
        submitting: false,
        error: credentialsError(action.status, action.detail, action.retryAfter),
      };
    }

    case "SWITCH_METHOD": {
      if (state.step !== "mfa") return state;
      const next =
        action.method ?? (state.method === "totp" ? "recovery_code" : "totp");
      if (!state.methods.includes(next)) return state;
      return { ...state, method: next, error: null };
    }

    case "EXPIRED":
      if (state.step !== "mfa") return state;
      return { ...initialLoginState, error: { kind: "mfa_expired" } };

    case "RESTART":
      return { ...initialLoginState, error: action.error ?? null };

    default:
      return state;
  }
}

export function isMfaChallengeExpired(state: LoginState, now: number): boolean {
  return state.step === "mfa" && state.expiresAt !== null && now >= state.expiresAt;
}

/**
 * Normalize what the user typed: TOTP → digits only; recovery code →
 * lowercase `xxxx-xxxx` (spaces removed, dash inserted when missing).
 */
export function normalizeMfaCode(raw: string, method: MfaMethod): string {
  if (method === "totp") return raw.replace(/\D/g, "").slice(0, 6);
  const compact = raw.toLowerCase().replace(/[\s-]/g, "");
  if (/^[a-z0-9]{8}$/.test(compact)) return `${compact.slice(0, 4)}-${compact.slice(4)}`;
  return raw.trim().toLowerCase().replace(/\s+/g, "");
}

export function isMfaCodeComplete(code: string, method: MfaMethod): boolean {
  const normalized = normalizeMfaCode(code, method);
  return method === "totp" ? /^\d{6}$/.test(normalized) : /^[a-z0-9]{4}-[a-z0-9]{4}$/.test(normalized);
}
