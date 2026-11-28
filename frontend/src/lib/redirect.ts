/**
 * Validation for the `?next=` post-login redirect.
 * Only relative, same-origin, in-app paths are accepted — never a full URL,
 * a protocol-relative URL (`//evil.com`), or a backslash trick (`/\evil.com`).
 */

const AUTH_PATHS = [
  "/login",
  "/register",
  "/forgot-password",
  "/reset-password",
  "/auth/callback",
  "/auth/accept-invite",
  "/security/mfa-setup",
];

const PLACEHOLDER_ORIGIN = "https://lexflow.invalid";

export function safeNextPath(
  raw: string | null | undefined,
  fallback: string = "/",
): string {
  if (!raw || typeof raw !== "string") return fallback;
  const value = raw.trim();
  if (!value.startsWith("/")) return fallback;
  if (value.startsWith("//")) return fallback;
  if (value.includes("\\")) return fallback;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(value)) return fallback;

  let parsed: URL;
  try {
    parsed = new URL(value, PLACEHOLDER_ORIGIN);
  } catch {
    return fallback;
  }
  if (parsed.origin !== PLACEHOLDER_ORIGIN) return fallback;

  const path = parsed.pathname;
  if (AUTH_PATHS.some((p) => path === p || path.startsWith(`${p}/`))) {
    return fallback;
  }
  return `${path}${parsed.search}${parsed.hash}`;
}

/** Builds `/login?next=...` for the given in-app location. */
export function buildLoginRedirect(
  currentPath: string,
  extraParams: Record<string, string> = {},
): string {
  const params = new URLSearchParams(extraParams);
  const next = safeNextPath(currentPath, "");
  if (next && next !== "/") params.set("next", next);
  const qs = params.toString();
  return qs ? `/login?${qs}` : "/login";
}
