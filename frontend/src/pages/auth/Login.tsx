import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Scale, AlertCircle, Loader2, Mail, Lock, Info } from "lucide-react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { safeNextPath } from "../../lib/redirect";
import { loginErrorMessage, oauthErrorMessage } from "../../lib/authMessages";
import { useLoginFlow } from "../../hooks/useLoginFlow";
import { MfaChallengeForm } from "../../components/auth/MfaChallengeForm";
import { SsoButtons } from "../../components/auth/SsoButtons";
import { LegalFooterLinks } from "../../components/LegalFooterLinks";

export default function Login() {
  const { isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { t } = useTranslation();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  const nextPath = safeNextPath(searchParams.get("next"));
  const flow = useLoginFlow(() => navigate(nextPath, { replace: true }));
  const { state, rateLimited, retryLeft } = flow;

  const notice = useMemo(() => {
    if (searchParams.get("reason") === "expired") return t("auth.sessionExpired");
    if (searchParams.get("invited") === "1") return t("auth.invitationAccepted");
    if (searchParams.get("reset") === "1") return t("auth.passwordResetDone");
    return null;
  }, [searchParams, t]);

  // SSO errors arrive as ?error=<code>; hide them once the user acts.
  const ssoError = state.error === null && !state.submitting && state.step === "credentials"
    ? oauthErrorMessage(searchParams.get("error"), t)
    : null;
  const errorMessage = loginErrorMessage(state.error, t, retryLeft) ?? ssoError;

  // Already signed in (the app-start refresh found a session).
  if (isAuthenticated && state.step === "credentials" && !state.submitting) {
    return <Navigate to={nextPath} replace />;
  }

  const handleLogin = (e: React.FormEvent) => {
    e.preventDefault();
    if (rateLimited || state.submitting) return;
    void flow.submitCredentials(email, password);
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4">
      <div className="mb-8 flex flex-col items-center">
        <div className="bg-primary p-3 rounded-xl shadow-lg shadow-primary/20 mb-4">
          <Scale className="h-10 w-10 text-primary-foreground" aria-hidden="true" />
        </div>
        <h1 className="text-4xl font-serif font-bold text-slate-900 tracking-tight">
          LexFlow
        </h1>
        <p className="text-slate-600 mt-2 font-medium">{t("auth.tagline")}</p>
      </div>

      <main className="w-full max-w-md bg-white rounded-2xl shadow-xl border border-slate-100 overflow-hidden">
        <div className="p-8">
          {state.step === "mfa" ? (
            <MfaChallengeForm
              method={state.method}
              methods={state.methods}
              submitting={state.submitting}
              error={errorMessage}
              disabled={rateLimited}
              onSubmit={(code) => void flow.submitCode(code)}
              onSwitchMethod={flow.switchMethod}
              onCancel={() => {
                setPassword("");
                flow.restart();
              }}
            />
          ) : (
            <>
              <h2 className="text-2xl font-bold text-slate-800 mb-2">
                {t("auth.welcomeBack")}
              </h2>
              <p className="text-muted-foreground mb-8 text-sm">
                {t("auth.signInToWorkspace")}
              </p>

              {notice && !errorMessage && (
                <div
                  role="status"
                  className="mb-6 p-3 bg-blue-50 border border-blue-200 rounded-lg flex items-center gap-2 text-sm text-blue-800"
                >
                  <Info className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{notice}</span>
                </div>
              )}

              {errorMessage && (
                <div
                  role="alert"
                  className="mb-6 p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-700"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{errorMessage}</span>
                </div>
              )}

              <form onSubmit={handleLogin} className="space-y-4">
                <div>
                  <label htmlFor="login-email" className="block text-sm font-medium text-slate-700 mb-1">
                    {t("auth.emailAddress")}
                  </label>
                  <div className="relative">
                    <Mail className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                    <input
                      id="login-email"
                      type="email"
                      required
                      autoComplete="username"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className="w-full ps-9 pe-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-purple-500/40 focus:border-purple-500"
                      placeholder={t("auth.emailPlaceholder")}
                      dir="ltr"
                    />
                  </div>
                </div>

                <div>
                  <div className="flex justify-between items-center mb-1">
                    <label htmlFor="login-password" className="block text-sm font-medium text-slate-700">
                      {t("auth.password")}
                    </label>
                    <Link
                      to="/forgot-password"
                      className="text-xs text-purple-700 hover:text-purple-800 font-medium"
                    >
                      {t("auth.forgot")}
                    </Link>
                  </div>
                  <div className="relative">
                    <Lock className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                    <input
                      id="login-password"
                      type="password"
                      required
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="w-full ps-9 pe-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-purple-500/40 focus:border-purple-500"
                      placeholder={t("auth.passwordPlaceholder")}
                    />
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={state.submitting || rateLimited}
                  className="w-full flex items-center justify-center gap-2 py-2.5 mt-2 bg-purple-600 hover:bg-purple-700 text-white rounded-lg font-medium transition-colors disabled:opacity-50"
                >
                  {state.submitting ? (
                    <Loader2 className="h-5 w-5 animate-spin" aria-label={t("common.loading")} />
                  ) : (
                    t("auth.login")
                  )}
                </button>
              </form>

              <SsoButtons next={nextPath} />

              <div className="mt-8 text-center text-sm">
                <span className="text-slate-600">{t("auth.noAccount")} </span>
                <Link
                  to="/register"
                  className="text-purple-700 font-medium hover:underline"
                >
                  {t("auth.registerOrganization")}
                </Link>
              </div>
            </>
          )}
        </div>
      </main>

      <LegalFooterLinks className="mt-6" />
    </div>
  );
}
