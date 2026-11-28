import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import api from "../../services/api";
import { useSnackbar } from "../../context/SnackbarContext";
import { getApiErrorMessage } from "../../lib/apiError";
import { MIN_PASSWORD_LENGTH } from "../../lib/passwordPolicy";

const inputClass =
  "w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary";

/** POST /v1/auth/change-password {current_password, new_password}. */
export function ChangePasswordSection() {
  const { t } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmNext, setConfirmNext] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (next.length < MIN_PASSWORD_LENGTH) {
      setError(t("auth.passwordTooShort", { count: MIN_PASSWORD_LENGTH }));
      return;
    }
    if (next !== confirmNext) {
      setError(t("auth.passwordsDoNotMatch"));
      return;
    }
    setSubmitting(true);
    try {
      await api.post("/v1/auth/change-password", {
        current_password: current,
        new_password: next,
      });
      setCurrent("");
      setNext("");
      setConfirmNext("");
      showSnackbar(t("settingsPage.passwordChanged"), { type: "success" });
    } catch (err) {
      setError(getApiErrorMessage(err, t("settingsPage.passwordChangeFailed")));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="mt-4 space-y-3 max-w-sm" aria-labelledby="change-password-title">
      <h3 id="change-password-title" className="text-sm font-semibold text-slate-700">
        {t("settingsPage.changePassword")}
      </h3>
      {error && (
        <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
          {error}
        </p>
      )}
      <div>
        <label htmlFor="current-password" className="block text-xs font-medium text-slate-700 mb-1">
          {t("settingsPage.currentPassword")}
        </label>
        <input
          id="current-password"
          type="password"
          required
          autoComplete="current-password"
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
          className={inputClass}
        />
      </div>
      <div>
        <label htmlFor="new-password" className="block text-xs font-medium text-slate-700 mb-1">
          {t("auth.newPassword")}
        </label>
        <input
          id="new-password"
          type="password"
          required
          minLength={MIN_PASSWORD_LENGTH}
          autoComplete="new-password"
          value={next}
          onChange={(e) => setNext(e.target.value)}
          className={inputClass}
        />
      </div>
      <div>
        <label htmlFor="confirm-new-password" className="block text-xs font-medium text-slate-700 mb-1">
          {t("auth.confirmNewPassword")}
        </label>
        <input
          id="confirm-new-password"
          type="password"
          required
          autoComplete="new-password"
          value={confirmNext}
          onChange={(e) => setConfirmNext(e.target.value)}
          className={inputClass}
        />
      </div>
      <button
        type="submit"
        disabled={submitting}
        className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-slate-900 text-white text-sm font-semibold hover:bg-slate-800 disabled:opacity-50"
      >
        {submitting && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
        {t("settingsPage.updatePassword")}
      </button>
    </form>
  );
}
