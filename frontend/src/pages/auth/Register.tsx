import { useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import {
  Scale,
  AlertCircle,
  Loader2,
  Mail,
  Lock,
  Building2,
  User,
} from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { Link, useNavigate } from "react-router-dom";
import api from "../../services/api";
import { getApiErrorMessage } from "../../lib/apiError";
import { LegalFooterLinks } from "../../components/LegalFooterLinks";
import { MIN_PASSWORD_LENGTH } from "../../lib/passwordPolicy";

const inputClass =
  "w-full ps-9 pe-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-purple-500/40 focus:border-purple-500";

export default function Register() {
  const { completeLogin } = useAuth();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [formData, setFormData] = useState({
    organization_name: "",
    full_name: "",
    email: "",
    password: "",
    confirm_password: "",
    accept_terms: false,
  });

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (formData.password !== formData.confirm_password) {
      setError(t("auth.passwordsDoNotMatch"));
      return;
    }
    if (formData.password.length < MIN_PASSWORD_LENGTH) {
      setError(t("auth.passwordTooShort", { count: MIN_PASSWORD_LENGTH }));
      return;
    }
    if (!formData.accept_terms) {
      setError(t("auth.mustAcceptTerms"));
      return;
    }

    setIsLoading(true);
    try {
      const response = await api.post("/v1/auth/register", {
        email: formData.email,
        password: formData.password,
        full_name: formData.full_name,
        organization_name: formData.organization_name,
        accept_terms: formData.accept_terms,
      });

      await completeLogin(response.data.access_token);
      navigate("/", { replace: true });
    } catch (err) {
      setError(getApiErrorMessage(err, t("auth.registrationFailed")));
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4">
      <main className="w-full max-w-md bg-white rounded-2xl shadow-xl border border-slate-100 overflow-hidden">
        <div className="bg-slate-900 p-8 text-center border-b border-slate-800">
          <div className="inline-flex items-center justify-center p-3 bg-white/10 rounded-xl mb-4 backdrop-blur-sm">
            <Scale className="h-8 w-8 text-white" aria-hidden="true" />
          </div>
          <h1 className="text-2xl font-serif font-bold text-white tracking-tight">
            LexFlow
          </h1>
          <p className="text-slate-300 mt-1 text-sm font-medium">
            {t("auth.createWorkspace")}
          </p>
        </div>

        <div className="p-8">
          {error && (
            <div
              role="alert"
              className="mb-6 p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-700"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleRegister} className="space-y-4">
            <div>
              <label htmlFor="reg-org" className="block text-sm font-medium text-slate-700 mb-1">
                {t("auth.organizationName")}
              </label>
              <div className="relative">
                <Building2 className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                <input
                  id="reg-org"
                  type="text"
                  required
                  autoComplete="organization"
                  value={formData.organization_name}
                  onChange={(e) =>
                    setFormData({ ...formData, organization_name: e.target.value })
                  }
                  className={inputClass}
                  placeholder={t("auth.organizationPlaceholder")}
                />
              </div>
            </div>

            <div className="relative pt-4">
              <div className="absolute inset-0 flex items-center pt-4" aria-hidden="true">
                <span className="w-full border-t border-slate-100" />
              </div>
              <div className="relative flex justify-center text-xs">
                <span className="bg-white px-2 text-slate-600 font-medium tracking-wider uppercase">
                  {t("auth.adminAccount")}
                </span>
              </div>
            </div>

            <div>
              <label htmlFor="reg-name" className="block text-sm font-medium text-slate-700 mb-1">
                {t("auth.fullName")}
              </label>
              <div className="relative">
                <User className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                <input
                  id="reg-name"
                  type="text"
                  required
                  autoComplete="name"
                  value={formData.full_name}
                  onChange={(e) => setFormData({ ...formData, full_name: e.target.value })}
                  className={inputClass}
                  placeholder={t("auth.fullNamePlaceholder")}
                />
              </div>
            </div>

            <div>
              <label htmlFor="reg-email" className="block text-sm font-medium text-slate-700 mb-1">
                {t("auth.workEmail")}
              </label>
              <div className="relative">
                <Mail className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                <input
                  id="reg-email"
                  type="email"
                  required
                  autoComplete="email"
                  dir="ltr"
                  value={formData.email}
                  onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                  className={inputClass}
                  placeholder={t("auth.workEmailPlaceholder")}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="reg-password" className="block text-sm font-medium text-slate-700 mb-1">
                  {t("auth.password")}
                </label>
                <div className="relative">
                  <Lock className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                  <input
                    id="reg-password"
                    type="password"
                    required
                    minLength={MIN_PASSWORD_LENGTH}
                    autoComplete="new-password"
                    value={formData.password}
                    onChange={(e) => setFormData({ ...formData, password: e.target.value })}
                    className={inputClass}
                    placeholder={t("auth.passwordPlaceholder")}
                  />
                </div>
              </div>
              <div>
                <label htmlFor="reg-confirm" className="block text-sm font-medium text-slate-700 mb-1">
                  {t("auth.confirmPassword")}
                </label>
                <div className="relative">
                  <Lock className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                  <input
                    id="reg-confirm"
                    type="password"
                    required
                    autoComplete="new-password"
                    value={formData.confirm_password}
                    onChange={(e) =>
                      setFormData({ ...formData, confirm_password: e.target.value })
                    }
                    className={inputClass}
                    placeholder={t("auth.passwordPlaceholder")}
                  />
                </div>
              </div>
            </div>

            <div className="flex items-start gap-2 pt-2">
              <input
                id="reg-accept-terms"
                type="checkbox"
                required
                checked={formData.accept_terms}
                onChange={(e) => setFormData({ ...formData, accept_terms: e.target.checked })}
                className="mt-0.5 h-4 w-4 rounded border-slate-400 text-purple-600 focus:ring-purple-500"
              />
              <label htmlFor="reg-accept-terms" className="text-sm text-slate-700 leading-snug">
                <Trans
                  i18nKey="auth.acceptTerms"
                  components={{
                    termsLink: (
                      <Link to="/terms" target="_blank" className="text-purple-700 font-medium underline" />
                    ),
                    privacyLink: (
                      <Link to="/privacy" target="_blank" className="text-purple-700 font-medium underline" />
                    ),
                  }}
                />
              </label>
            </div>

            <button
              type="submit"
              disabled={isLoading}
              className="w-full flex items-center justify-center gap-2 py-2.5 mt-6 bg-slate-900 hover:bg-slate-800 text-white rounded-lg font-medium transition-colors disabled:opacity-50"
            >
              {isLoading ? (
                <Loader2 className="h-5 w-5 animate-spin" aria-label={t("common.loading")} />
              ) : (
                t("auth.createWorkspaceButton")
              )}
            </button>
          </form>

          <div className="mt-8 text-center text-sm">
            <span className="text-slate-600">{t("auth.haveAccount")} </span>
            <Link to="/login" className="text-slate-900 font-semibold hover:underline">
              {t("auth.login")}
            </Link>
          </div>
        </div>
      </main>

      <LegalFooterLinks className="mt-6" />
    </div>
  );
}
