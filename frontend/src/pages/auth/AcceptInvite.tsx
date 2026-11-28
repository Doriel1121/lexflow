import { useState, useEffect } from "react";
import { Trans, useTranslation } from "react-i18next";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { UserPlus, Loader2, KeyRound } from "lucide-react";
import api from "../../services/api";
import { getApiErrorMessage } from "../../lib/apiError";
import { MIN_PASSWORD_LENGTH } from "../../lib/passwordPolicy";
import { LegalFooterLinks } from "../../components/LegalFooterLinks";

export default function AcceptInvite() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const token = searchParams.get("token");

  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [acceptTerms, setAcceptTerms] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) {
      setError(t("invite.noToken"));
    }
  }, [token, t]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password !== confirmPassword) {
      setError(t("auth.passwordsDoNotMatch"));
      return;
    }

    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(t("auth.passwordTooShort", { count: MIN_PASSWORD_LENGTH }));
      return;
    }

    if (!acceptTerms) {
      setError(t("auth.mustAcceptTerms"));
      return;
    }

    try {
      setLoading(true);
      setError(null);

      // Hit the backend accept-invite endpoint
      await api.post("/v1/invitations/accept", {
        token,
        password,
        full_name: fullName,
        accept_terms: acceptTerms,
      });

      // Redirect to login page with a localized success notice
      navigate("/login?invited=1", { replace: true });
    } catch (err) {
      setError(getApiErrorMessage(err, t("invite.failed")));
    } finally {
      setLoading(false);
    }
  };

  if (!token) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col justify-center items-center p-4">
        <div className="bg-white border text-center border-slate-200 rounded-2xl w-full max-w-md p-8 shadow-xl">
          <div className="h-12 w-12 bg-red-100 text-red-600 rounded-xl flex items-center justify-center mx-auto mb-4">
            <UserPlus className="h-6 w-6" />
          </div>
          <h2 className="text-2xl font-bold text-slate-900 mb-2">
            {t("invite.invalidLinkTitle")}
          </h2>
          <p className="text-slate-600 mb-6">{error}</p>
          <button
            onClick={() => navigate("/login")}
            className="w-full bg-slate-100 hover:bg-slate-200 text-slate-800 font-semibold py-3 rounded-xl transition-colors"
          >
            {t("invite.returnToLogin")}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col justify-center items-center p-4">
      <div className="bg-white border border-slate-200 rounded-2xl w-full max-w-md shadow-xl overflow-hidden">
        {/* Header */}
        <div className="p-8 pb-6 text-center border-b border-slate-100">
          <div className="h-14 w-14 bg-indigo-100 text-indigo-600 rounded-2xl flex items-center justify-center mx-auto mb-4 rotate-3 shadow-inner">
            <UserPlus className="h-7 w-7" />
          </div>
          <h2 className="text-2xl font-serif font-bold text-slate-900">
            {t("invite.title")}
          </h2>
          <p className="text-slate-600 mt-2">{t("invite.description")}</p>
        </div>

        {/* Form Body */}
        <div className="p-8 pt-6">
          <form onSubmit={handleSubmit} className="space-y-5">
            {error && (
              <div role="alert" className="p-3 rounded-lg bg-red-50 border border-red-200 text-sm text-red-700 font-medium">
                {error}
              </div>
            )}

            <div>
              <label htmlFor="invite-name" className="block text-sm font-semibold text-slate-700 mb-1.5">
                {t("auth.fullName")}
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 start-0 ps-3 flex items-center pointer-events-none text-slate-500">
                  <UserPlus className="h-5 w-5" />
                </div>
                <input
                  id="invite-name"
                  type="text"
                  required
                  autoComplete="name"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="block w-full ps-10 pe-3 py-2.5 border border-slate-200 rounded-xl text-slate-900 placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500 transition-colors"
                  placeholder={t("auth.fullNamePlaceholder")}
                />
              </div>
            </div>

            <div>
              <label htmlFor="invite-password" className="block text-sm font-semibold text-slate-700 mb-1.5">
                {t("auth.newPassword")}
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 start-0 ps-3 flex items-center pointer-events-none text-slate-500">
                  <KeyRound className="h-5 w-5" />
                </div>
                <input
                  id="invite-password"
                  type="password"
                  required
                  minLength={MIN_PASSWORD_LENGTH}
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="block w-full ps-10 pe-3 py-2.5 border border-slate-200 rounded-xl text-slate-900 placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500 transition-colors"
                  placeholder={t("auth.passwordConfirmPlaceholder")}
                />
              </div>
            </div>

            <div>
              <label htmlFor="invite-confirm" className="block text-sm font-semibold text-slate-700 mb-1.5">
                {t("auth.confirmNewPassword")}
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 start-0 ps-3 flex items-center pointer-events-none text-slate-500">
                  <KeyRound className="h-5 w-5" />
                </div>
                <input
                  id="invite-confirm"
                  type="password"
                  required
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="block w-full ps-10 pe-3 py-2.5 border border-slate-200 rounded-xl text-slate-900 placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500 transition-colors"
                  placeholder={t("auth.passwordRepeatPlaceholder")}
                />
              </div>
            </div>

            <div className="flex items-start gap-2">
              <input
                id="invite-accept-terms"
                type="checkbox"
                required
                checked={acceptTerms}
                onChange={(e) => setAcceptTerms(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-slate-400 text-indigo-600 focus:ring-indigo-500"
              />
              <label htmlFor="invite-accept-terms" className="text-sm text-slate-700 leading-snug">
                <Trans
                  i18nKey="auth.acceptTerms"
                  components={{
                    termsLink: <Link to="/terms" target="_blank" className="text-indigo-700 font-medium underline" />,
                    privacyLink: <Link to="/privacy" target="_blank" className="text-indigo-700 font-medium underline" />,
                  }}
                />
              </label>
            </div>

            <button
              type="submit"
              disabled={loading || !password || !confirmPassword || !fullName || !acceptTerms}
              className="w-full flex items-center justify-center gap-2 py-3 bg-primary-800 hover:bg-primary-900 text-white rounded-xl font-semibold transition-colors disabled:opacity-50 disabled:cursor-not-allowed shadow-md shadow-indigo-600/20 mt-6"
            >
              {loading ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                t("invite.submit")
              )}
            </button>
          </form>
        </div>
      </div>
      <LegalFooterLinks className="mt-6" />
    </div>
  );
}
