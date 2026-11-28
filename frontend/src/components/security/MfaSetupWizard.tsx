import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { CheckCheck, Copy, Loader2, RefreshCw } from "lucide-react";
import { enableMfa, startMfaSetup, type MfaSetup } from "../../services/auth";
import { queryKeys } from "../../lib/queryClient";
import { getApiErrorDetail, getHttpStatus } from "../../lib/apiError";
import { RecoveryCodesPanel } from "./RecoveryCodesPanel";
import { TotpCodeInput } from "./TotpCodeInput";

export type MfaSetupStep = "scan" | "codes";

interface MfaSetupWizardProps {
  /** After the user confirmed they saved their recovery codes. */
  onComplete: () => void;
  /** Lets a parent (e.g. a modal) block closing while codes are shown. */
  onStepChange?: (step: MfaSetupStep) => void;
}

/** Inline SVG → data URL for an <img>; never injected as HTML. */
export function svgToDataUrl(svg: string): string {
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

/** Groups a base32 secret in blocks of 4 for manual entry. */
function groupSecret(secret: string): string {
  return secret.replace(/\s+/g, "").replace(/(.{4})/g, "$1 ").trim();
}

/** TOTP enrolment: scan QR (or type the key) → confirm a code → save recovery codes. */
export function MfaSetupWizard({ onComplete, onStepChange }: MfaSetupWizardProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [setup, setSetup] = useState<MfaSetup | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [copied, setCopied] = useState(false);
  const startedRef = useRef(false);

  const setupMutation = useMutation({ mutationFn: startMfaSetup, onSuccess: setSetup });
  const enableMutation = useMutation({
    mutationFn: enableMfa,
    onSuccess: (recoveryCodes) => {
      setCodes(recoveryCodes);
      onStepChange?.("codes");
      void queryClient.invalidateQueries({ queryKey: queryKeys.mfaStatus });
    },
  });

  // Each setup call issues a new pending secret, so start exactly once
  // (StrictMode re-runs effects in development).
  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    setupMutation.mutate();
  }, [setupMutation]);

  if (codes) {
    return <RecoveryCodesPanel codes={codes} onDone={onComplete} />;
  }

  if (setupMutation.isError) {
    return (
      <div className="space-y-3">
        <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
          {getApiErrorDetail(setupMutation.error) ?? t("mfa.setup.startFailed")}
        </p>
        <button
          type="button"
          onClick={() => setupMutation.mutate()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          {t("common.refresh")}
        </button>
      </div>
    );
  }

  if (!setup) {
    return (
      <div className="flex items-center justify-center py-10" role="status">
        <Loader2 className="h-6 w-6 animate-spin text-slate-500" aria-label={t("common.loading")} />
      </div>
    );
  }

  const enableError = enableMutation.isError
    ? [400, 401, 422].includes(getHttpStatus(enableMutation.error) ?? 0)
      ? t("mfa.setup.invalidCode")
      : getApiErrorDetail(enableMutation.error) ?? t("common.error")
    : null;

  const copySecret = async () => {
    try {
      await navigator.clipboard.writeText(setup.secret);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked */
    }
  };

  return (
    <form
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault();
        if (code.length === 6 && !enableMutation.isPending) enableMutation.mutate(code);
      }}
    >
      <ol className="space-y-5 list-none">
        <li>
          <p className="text-sm font-semibold text-slate-800">{t("mfa.setup.step1")}</p>
          <p className="text-xs text-slate-600 mt-1">{t("mfa.setup.step1Hint")}</p>
          <div className="mt-3 flex flex-col sm:flex-row items-start gap-4">
            <img
              src={svgToDataUrl(setup.qr_svg)}
              alt={t("mfa.setup.qrAlt")}
              width={176}
              height={176}
              className="h-44 w-44 rounded-lg border border-slate-200 bg-white p-2"
            />
            <div className="min-w-0">
              <p className="text-xs text-slate-600">{t("mfa.setup.manualEntry")}</p>
              <div className="mt-1 flex items-center gap-2">
                <code dir="ltr" className="rounded-md bg-slate-100 px-2 py-1 font-mono text-sm text-slate-800 break-all select-all">
                  {groupSecret(setup.secret)}
                </code>
                <button
                  type="button"
                  onClick={() => void copySecret()}
                  aria-label={t("mfa.setup.copySecret")}
                  title={t("mfa.setup.copySecret")}
                  className="shrink-0 rounded-lg border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-50"
                >
                  {copied ? <CheckCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
                </button>
              </div>
            </div>
          </div>
        </li>
        <li>
          <p className="text-sm font-semibold text-slate-800 mb-2">{t("mfa.setup.step2")}</p>
          <TotpCodeInput label={t("auth.mfa.codeLabel")} value={code} onChange={setCode} invalid={!!enableError} />
        </li>
      </ol>

      {enableError && (
        <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
          {enableError}
        </p>
      )}

      <button
        type="submit"
        disabled={code.length !== 6 || enableMutation.isPending}
        className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
      >
        {enableMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
        {t("mfa.setup.enable")}
      </button>
    </form>
  );
}
