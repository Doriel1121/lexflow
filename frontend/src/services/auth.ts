/**
 * Auth / security API: sign-in (+ MFA step), SSO providers and account
 * linking, TOTP management, and org-level security settings.
 */
import api, { API_BASE_URL } from "./api";

export type SsoProvider = "microsoft" | "google";
export const SSO_PROVIDERS: SsoProvider[] = ["microsoft", "google"];

export type MfaMethod = "totp" | "recovery_code";

export interface SessionPayload {
  access_token: string;
  token_type?: string;
  user?: unknown;
}

export interface MfaChallengePayload {
  mfa_required: true;
  mfa_token: string;
  methods?: MfaMethod[];
}

export type LoginResponse = SessionPayload | MfaChallengePayload;

export function isMfaChallenge(data: unknown): data is MfaChallengePayload {
  return (
    !!data &&
    typeof data === "object" &&
    (data as { mfa_required?: unknown }).mfa_required === true &&
    typeof (data as { mfa_token?: unknown }).mfa_token === "string"
  );
}

export function isSessionPayload(data: unknown): data is SessionPayload {
  return (
    !!data &&
    typeof data === "object" &&
    typeof (data as { access_token?: unknown }).access_token === "string" &&
    !!(data as { access_token: string }).access_token
  );
}

/** POST /v1/auth/login (OAuth2 password form). */
export async function passwordLogin(email: string, password: string): Promise<LoginResponse> {
  const body = new URLSearchParams();
  body.append("username", email); // OAuth2 expects "username"
  body.append("password", password);
  const res = await api.post<LoginResponse>("/v1/auth/login", body, {
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    skipAuthRefresh: true,
  });
  return res.data;
}

/** POST /v1/auth/mfa/verify — exchanges the short-lived mfa_token + code for a session (sets the refresh cookie). */
export async function verifyMfa(mfaToken: string, code: string): Promise<SessionPayload> {
  const res = await api.post<SessionPayload>(
    "/v1/auth/mfa/verify",
    { mfa_token: mfaToken, code },
    { withCredentials: true, skipAuthRefresh: true },
  );
  return res.data;
}

// ── SSO ────────────────────────────────────────────────────────────────────

export type AuthProviders = Record<SsoProvider, boolean>;

/** GET /v1/auth/providers (public). */
export async function getAuthProviders(): Promise<AuthProviders> {
  const res = await api.get<Partial<AuthProviders>>("/v1/auth/providers", { skipAuthRefresh: true });
  return { microsoft: !!res.data?.microsoft, google: !!res.data?.google };
}

/** Full-page navigation target that starts the provider's sign-in flow. */
export function ssoLoginUrl(provider: SsoProvider): string {
  return `${API_BASE_URL}/v1/auth/login/${encodeURIComponent(provider)}`;
}

/** GET /v1/auth/identities → providers linked to the current user. */
export async function getLinkedIdentities(): Promise<string[]> {
  const res = await api.get<{ linked?: string[] }>("/v1/auth/identities");
  return Array.isArray(res.data?.linked) ? res.data.linked : [];
}

/**
 * POST /v1/auth/link/{provider} → `{authorize_url}`. The response sets an
 * httpOnly state cookie, so it must be sent with credentials.
 */
export async function startProviderLink(provider: SsoProvider): Promise<string> {
  const res = await api.post<{ authorize_url: string }>(
    `/v1/auth/link/${encodeURIComponent(provider)}`,
    {},
    { withCredentials: true },
  );
  return res.data.authorize_url;
}

/** DELETE /v1/auth/link/{provider} → 204 (400 when it would leave no way to sign in). */
export async function unlinkProvider(provider: SsoProvider): Promise<void> {
  await api.delete(`/v1/auth/link/${encodeURIComponent(provider)}`);
}

// ── TOTP ───────────────────────────────────────────────────────────────────

export interface MfaStatus {
  enabled: boolean;
  required_by_org: boolean;
  recovery_codes_remaining: number;
}

export interface MfaSetup {
  secret: string;
  otpauth_uri: string;
  qr_svg: string;
}

export async function getMfaStatus(): Promise<MfaStatus> {
  const res = await api.get<MfaStatus>("/v1/auth/mfa/status");
  return {
    enabled: !!res.data?.enabled,
    required_by_org: !!res.data?.required_by_org,
    recovery_codes_remaining: Number(res.data?.recovery_codes_remaining ?? 0),
  };
}

export async function startMfaSetup(): Promise<MfaSetup> {
  const res = await api.post<MfaSetup>("/v1/auth/mfa/setup", {});
  return res.data;
}

export async function enableMfa(code: string): Promise<string[]> {
  const res = await api.post<{ recovery_codes: string[] }>("/v1/auth/mfa/enable", { code });
  return res.data.recovery_codes ?? [];
}

export async function disableMfa(password: string, code: string): Promise<void> {
  await api.post("/v1/auth/mfa/disable", { password, code });
}

export async function regenerateRecoveryCodes(code: string): Promise<string[]> {
  const res = await api.post<{ recovery_codes: string[] }>("/v1/auth/mfa/recovery-codes", { code });
  return res.data.recovery_codes ?? [];
}

// ── Organization security (org admins) ──────────────────────────────────────

export type AiProcessingPolicy = "allowed" | "redacted" | "self_hosted_only";
export const AI_POLICIES: AiProcessingPolicy[] = ["allowed", "redacted", "self_hosted_only"];

export interface OrganizationSecurity {
  require_mfa: boolean;
  ai_processing_policy: AiProcessingPolicy;
}

function normalizePolicy(value: unknown): AiProcessingPolicy {
  return AI_POLICIES.includes(value as AiProcessingPolicy) ? (value as AiProcessingPolicy) : "allowed";
}

/** GET /v1/organizations/{id} — only the security-related fields. */
export async function getOrganizationSecurity(orgId: number): Promise<OrganizationSecurity> {
  const res = await api.get<{ require_mfa?: boolean; ai_processing_policy?: string }>(`/v1/organizations/${orgId}`);
  return {
    require_mfa: !!res.data?.require_mfa,
    ai_processing_policy: normalizePolicy(res.data?.ai_processing_policy),
  };
}

export async function setOrganizationRequireMfa(orgId: number, requireMfa: boolean): Promise<boolean> {
  const res = await api.patch<{ require_mfa: boolean }>(`/v1/organizations/${orgId}/security`, {
    require_mfa: requireMfa,
  });
  return !!res.data?.require_mfa;
}

export async function setOrganizationAiPolicy(orgId: number, policy: AiProcessingPolicy): Promise<AiProcessingPolicy> {
  const res = await api.patch<{ ai_processing_policy: string }>(`/v1/organizations/${orgId}/ai-policy`, { policy });
  return normalizePolicy(res.data?.ai_processing_policy);
}
