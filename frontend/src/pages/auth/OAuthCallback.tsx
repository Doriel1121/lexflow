import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useAuth } from "../../context/AuthContext";
import { refreshAccessToken } from "../../services/api";
import { getAccessToken } from "../../lib/authToken";
import { safeNextPath } from "../../lib/redirect";
import { mfaChallengeState } from "../../lib/mfaLogin";
import { loginErrorMessage } from "../../lib/authMessages";
import { useLoginFlow } from "../../hooks/useLoginFlow";
import { MfaChallengeForm } from "../../components/auth/MfaChallengeForm";
import { takePostLoginNext } from "../../components/auth/SsoButtons";
import { AuthCardShell } from "./AuthCardShell";
import { captureSsoMfaChallenge, clearSsoMfaChallenge, getSsoMfaChallenge } from "../../lib/ssoCallback";

interface CallbackParams {
  error: string | null;
  mfaToken: string | null;
  methods: string[] | null;
}

function readCallbackParams(): CallbackParams {
  // main.tsx already moved any mfa_token into memory; this covers a callback
  // reached without a full page load.
  captureSsoMfaChallenge();
  const challenge = getSsoMfaChallenge();
  return {
    error: new URLSearchParams(window.location.search).get("error"),
    mfaToken: challenge?.mfaToken ?? null,
    methods: challenge?.methods ?? null,
  };
}

function Spinner({ label }: { label: string }) {
  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-50">
      <div className="text-center" role="status" aria-live="polite">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary mx-auto mb-4" aria-hidden="true" />
        <p className="text-slate-700">{label}</p>
      </div>
    </div>
  );
}

/**
 * Landing page for the backend SSO redirect (`/auth/callback`).
 *
 * - `?error=<code>` → back to /login with a localized message.
 * - `?mfa_token=…` → the user has MFA on: the token was moved out of the URL
 *   at app start (lib/ssoCallback); show the code step, then
 *   POST /v1/auth/mfa/verify.
 * - otherwise the backend has set the httpOnly refresh cookie (never a token
 *   in the URL); the app-start bootstrap already exchanged it.
 */
export default function OAuthCallback() {
  const navigate = useNavigate();
  const { isAuthenticated, completeLogin } = useAuth();
  const { t } = useTranslation();
  const [params] = useState(readCallbackParams);
  const [next] = useState(() => safeNextPath(takePostLoginNext()));
  const startedRef = useRef(false);

  const flow = useLoginFlow(
    () => {
      clearSsoMfaChallenge();
      navigate(next, { replace: true });
    },
    params.mfaToken ? mfaChallengeState(params.mfaToken, params.methods, Date.now()) : undefined,
  );

  // The MFA step ended without a session (expired / cancelled): restart sign-in.
  useEffect(() => {
    if (!params.mfaToken || flow.state.step !== "credentials") return;
    clearSsoMfaChallenge();
    const err = flow.state.error?.kind === "mfa_expired" ? "?error=mfa_expired" : "";
    navigate(`/login${err}`, { replace: true });
  }, [params.mfaToken, flow.state.step, flow.state.error, navigate]);

  useEffect(() => {
    if (params.mfaToken) return;
    // StrictMode runs effects twice in dev; the refresh cookie rotates, so
    // the exchange must happen at most once.
    if (startedRef.current) return;
    startedRef.current = true;

    if (params.error) {
      navigate(`/login?error=${encodeURIComponent(params.error)}`, { replace: true });
      return;
    }
    if (isAuthenticated) {
      navigate(next, { replace: true });
      return;
    }
    (async () => {
      try {
        // Normally the bootstrap already did this; retry once in case the
        // cookie landed after it ran.
        const token = getAccessToken() ?? (await refreshAccessToken());
        await completeLogin(token);
        navigate(next, { replace: true });
      } catch {
        navigate("/login?error=oauth_failed", { replace: true });
      }
    })();
  }, [params, isAuthenticated, next, navigate, completeLogin]);

  if (params.mfaToken && flow.state.step === "mfa") {
    return (
      <AuthCardShell title={t("auth.mfa.ssoTitle")}>
        <MfaChallengeForm
          method={flow.state.method}
          methods={flow.state.methods}
          submitting={flow.state.submitting}
          error={loginErrorMessage(flow.state.error, t, flow.retryLeft)}
          disabled={flow.rateLimited}
          onSubmit={(code) => void flow.submitCode(code)}
          onSwitchMethod={flow.switchMethod}
          onCancel={flow.restart}
        />
      </AuthCardShell>
    );
  }

  return <Spinner label={t("auth.completingSignIn")} />;
}
