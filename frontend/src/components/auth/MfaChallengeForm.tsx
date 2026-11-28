import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { AlertCircle, ArrowLeft, KeyRound, Loader2, ShieldCheck } from "lucide-react";
import { isMfaCodeComplete, normalizeMfaCode, type MfaMethod } from "../../lib/mfaLogin";

interface MfaChallengeFormProps {
  method: MfaMethod;
  methods: MfaMethod[];
  submitting: boolean;
  /** Localized error to show, if any. */
  error: string | null;
  /** Disable submit (e.g. while rate limited). */
  disabled?: boolean;
  onSubmit: (code: string) => void;
  onSwitchMethod: () => void;
  onCancel: () => void;
}

/** The "enter your code" step shared by password sign-in and the SSO callback. */
export function MfaChallengeForm({
  method,
  methods,
  submitting,
  error,
  disabled = false,
  onSubmit,
  onSwitchMethod,
  onCancel,
}: MfaChallengeFormProps) {
  const { t } = useTranslation();
  const inputId = useId();
  const hintId = useId();
  const [code, setCode] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  // New method → clear the field and focus it.
  useEffect(() => {
    setCode("");
    inputRef.current?.focus();
  }, [method]);

  const isTotp = method === "totp";
  const canSwitch = methods.includes(isTotp ? "recovery_code" : "totp");
  const complete = isMfaCodeComplete(code, method);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!complete || submitting || disabled) return;
    onSubmit(normalizeMfaCode(code, method));
  };

  return (
    <div>
      <div className="flex items-center gap-3 mb-2">
        <div className="p-2 rounded-lg bg-purple-50 text-purple-700">
          {isTotp ? <ShieldCheck className="h-5 w-5" aria-hidden="true" /> : <KeyRound className="h-5 w-5" aria-hidden="true" />}
        </div>
        <h2 className="text-2xl font-bold text-slate-800">{t("auth.mfa.title")}</h2>
      </div>
      <p id={hintId} className="text-sm text-slate-600 mb-6">
        {isTotp ? t("auth.mfa.totpHint") : t("auth.mfa.recoveryHint")}
      </p>

      {error && (
        <div
          role="alert"
          className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-700"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <div>
          <label htmlFor={inputId} className="block text-sm font-medium text-slate-700 mb-1">
            {isTotp ? t("auth.mfa.codeLabel") : t("auth.mfa.recoveryLabel")}
          </label>
          <input
            ref={inputRef}
            id={inputId}
            type="text"
            dir="ltr"
            autoFocus
            required
            aria-describedby={hintId}
            aria-invalid={error ? true : undefined}
            inputMode={isTotp ? "numeric" : "text"}
            autoComplete={isTotp ? "one-time-code" : "off"}
            autoCapitalize="off"
            spellCheck={false}
            maxLength={isTotp ? 6 : 9}
            placeholder={isTotp ? "123456" : "xxxx-xxxx"}
            value={code}
            onChange={(e) => setCode(isTotp ? normalizeMfaCode(e.target.value, "totp") : e.target.value)}
            className="w-full px-3 py-2.5 border border-slate-300 rounded-lg text-center text-lg font-mono tracking-[0.3em] focus:outline-none focus:ring-2 focus:ring-purple-500/40 focus:border-purple-500"
          />
        </div>

        <button
          type="submit"
          disabled={!complete || submitting || disabled}
          className="w-full flex items-center justify-center gap-2 py-2.5 bg-purple-600 hover:bg-purple-700 text-white rounded-lg font-medium transition-colors disabled:opacity-50"
        >
          {submitting ? <Loader2 className="h-5 w-5 animate-spin" aria-label={t("common.loading")} /> : t("auth.mfa.verify")}
        </button>
      </form>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3 text-sm">
        <button
          type="button"
          onClick={onCancel}
          className="inline-flex items-center gap-1 text-slate-600 hover:text-slate-900 font-medium"
        >
          <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
          {t("auth.mfa.backToSignIn")}
        </button>
        {canSwitch && (
          <button type="button" onClick={onSwitchMethod} className="text-purple-700 hover:text-purple-800 font-medium">
            {isTotp ? t("auth.mfa.useRecoveryCode") : t("auth.mfa.useAuthenticator")}
          </button>
        )}
      </div>
    </div>
  );
}
