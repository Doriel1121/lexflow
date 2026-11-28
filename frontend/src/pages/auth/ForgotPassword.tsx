import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { AlertCircle, CheckCircle2, Loader2, Mail } from "lucide-react";
import api from "../../services/api";
import { getApiErrorMessage } from "../../lib/apiError";
import { AuthCardShell } from "./AuthCardShell";

export default function ForgotPassword() {
  const { t } = useTranslation();
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      // Always 202 — the backend never reveals whether the account exists.
      await api.post("/v1/auth/password-reset/request", { email }, { skipAuthRefresh: true });
      setSent(true);
    } catch (err) {
      setError(getApiErrorMessage(err, t("auth.requestFailed")));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthCardShell title={t("auth.forgotTitle")} description={sent ? undefined : t("auth.forgotDescription")}>
      {sent ? (
        <div role="status" className="p-4 bg-emerald-50 border border-emerald-200 rounded-lg flex gap-3 text-sm text-emerald-800">
          <CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden="true" />
          <span>{t("auth.resetLinkSent", { email })}</span>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && (
            <div role="alert" className="p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-700">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}
          <div>
            <label htmlFor="forgot-email" className="block text-sm font-medium text-slate-700 mb-1">
              {t("auth.emailAddress")}
            </label>
            <div className="relative">
              <Mail className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
              <input
                id="forgot-email"
                type="email"
                required
                autoComplete="email"
                dir="ltr"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full ps-9 pe-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-purple-500/40 focus:border-purple-500"
                placeholder={t("auth.emailPlaceholder")}
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={submitting}
            className="w-full flex items-center justify-center gap-2 py-2.5 bg-purple-600 hover:bg-purple-700 text-white rounded-lg font-medium transition-colors disabled:opacity-50"
          >
            {submitting ? <Loader2 className="h-5 w-5 animate-spin" aria-label={t("common.loading")} /> : t("auth.sendResetLink")}
          </button>
        </form>
      )}
      <div className="mt-6 text-center text-sm">
        <Link to="/login" className="text-purple-700 font-medium hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    </AuthCardShell>
  );
}
