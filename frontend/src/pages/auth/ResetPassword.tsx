import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { AlertCircle, KeyRound, Loader2 } from "lucide-react";
import api from "../../services/api";
import { getApiErrorMessage } from "../../lib/apiError";
import { AuthCardShell } from "./AuthCardShell";
import { MIN_PASSWORD_LENGTH } from "../../lib/passwordPolicy";

export default function ResetPassword() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token");

  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!token) {
    return (
      <AuthCardShell title={t("auth.resetTitle")}>
        <div role="alert" className="p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-700">
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t("auth.resetInvalidLink")}</span>
        </div>
        <div className="mt-6 text-center text-sm">
          <Link to="/forgot-password" className="text-purple-700 font-medium hover:underline">
            {t("auth.requestNewLink")}
          </Link>
        </div>
      </AuthCardShell>
    );
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(t("auth.passwordTooShort", { count: MIN_PASSWORD_LENGTH }));
      return;
    }
    if (password !== confirmPassword) {
      setError(t("auth.passwordsDoNotMatch"));
      return;
    }
    setSubmitting(true);
    try {
      await api.post(
        "/v1/auth/password-reset/confirm",
        { token, new_password: password },
        { skipAuthRefresh: true },
      );
      navigate("/login?reset=1", { replace: true });
    } catch (err) {
      setError(getApiErrorMessage(err, t("auth.resetFailed")));
    } finally {
      setSubmitting(false);
    }
  };

  const inputClass =
    "w-full ps-9 pe-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-purple-500/40 focus:border-purple-500";

  return (
    <AuthCardShell title={t("auth.resetTitle")}>
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div role="alert" className="p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
        )}
        <div>
          <label htmlFor="reset-password" className="block text-sm font-medium text-slate-700 mb-1">
            {t("auth.newPassword")}
          </label>
          <div className="relative">
            <KeyRound className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
            <input
              id="reset-password"
              type="password"
              required
              minLength={MIN_PASSWORD_LENGTH}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={inputClass}
              placeholder={t("auth.passwordConfirmPlaceholder")}
            />
          </div>
        </div>
        <div>
          <label htmlFor="reset-confirm" className="block text-sm font-medium text-slate-700 mb-1">
            {t("auth.confirmNewPassword")}
          </label>
          <div className="relative">
            <KeyRound className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
            <input
              id="reset-confirm"
              type="password"
              required
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className={inputClass}
              placeholder={t("auth.passwordRepeatPlaceholder")}
            />
          </div>
        </div>
        <button
          type="submit"
          disabled={submitting}
          className="w-full flex items-center justify-center gap-2 py-2.5 bg-purple-600 hover:bg-purple-700 text-white rounded-lg font-medium transition-colors disabled:opacity-50"
        >
          {submitting ? <Loader2 className="h-5 w-5 animate-spin" aria-label={t("common.loading")} /> : t("auth.resetPasswordButton")}
        </button>
      </form>
      <div className="mt-6 text-center text-sm">
        <Link to="/login" className="text-purple-700 font-medium hover:underline">
          {t("auth.backToLogin")}
        </Link>
      </div>
    </AuthCardShell>
  );
}
