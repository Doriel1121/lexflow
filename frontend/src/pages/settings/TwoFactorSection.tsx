import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Loader2, ShieldCheck, ShieldOff } from "lucide-react";
import { Modal } from "../../components/ui/Modal";
import { MfaSetupWizard, type MfaSetupStep } from "../../components/security/MfaSetupWizard";
import { RecoveryCodesPanel } from "../../components/security/RecoveryCodesPanel";
import { TotpCodeInput } from "../../components/security/TotpCodeInput";
import { useSnackbar } from "../../context/SnackbarContext";
import { disableMfa, getMfaStatus, regenerateRecoveryCodes } from "../../services/auth";
import { queryKeys } from "../../lib/queryClient";
import { getApiErrorDetail, getHttpStatus } from "../../lib/apiError";

const LOW_RECOVERY_CODES = 3;

const inputClass =
  "w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary";

type Mode = null | "setup" | "disable" | "regenerate";

/** Personal two-factor authentication (TOTP) — every user. */
export function TwoFactorSection() {
  const { t } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<Mode>(null);
  const [setupStep, setSetupStep] = useState<MfaSetupStep>("scan");

  // Disable / regenerate form state
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [newCodes, setNewCodes] = useState<string[] | null>(null);

  const statusQuery = useQuery({ queryKey: queryKeys.mfaStatus, queryFn: getMfaStatus });
  const status = statusQuery.data;

  const invalidateStatus = () => queryClient.invalidateQueries({ queryKey: queryKeys.mfaStatus });

  const disableMutation = useMutation({
    mutationFn: () => disableMfa(password, code),
    onSuccess: () => {
      closeModal();
      void invalidateStatus();
      showSnackbar(t("mfa.settings.disabled"), { type: "success" });
    },
  });

  const regenerateMutation = useMutation({
    mutationFn: () => regenerateRecoveryCodes(code),
    onSuccess: (codes) => {
      setNewCodes(codes);
      void invalidateStatus();
    },
  });

  function closeModal() {
    setMode(null);
    setSetupStep("scan");
    setPassword("");
    setCode("");
    setNewCodes(null);
    disableMutation.reset();
    regenerateMutation.reset();
  }

  /** Codes are shown exactly once: don't let a stray Escape/backdrop click discard them. */
  const showingCodes = (mode === "setup" && setupStep === "codes") || (mode === "regenerate" && newCodes !== null);

  const mutationError = (err: unknown) => {
    const status = getHttpStatus(err);
    const detail = getApiErrorDetail(err);
    if (status === 401 || status === 422) return detail ?? t("mfa.setup.invalidCode");
    return detail ?? t("common.error");
  };

  return (
    <div className="bg-white rounded-2xl p-6">
      <div className="flex items-center justify-between gap-3 mb-2">
        <div className="flex items-center gap-3">
          <ShieldCheck className="h-5 w-5 text-slate-500" aria-hidden="true" />
          <h2 className="font-semibold text-slate-700">{t("mfa.settings.title")}</h2>
        </div>
        {status && (
          <span
            className={`text-xs font-semibold px-2 py-0.5 rounded-full ${status.enabled ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"}`}
          >
            {status.enabled ? t("mfa.settings.on") : t("mfa.settings.off")}
          </span>
        )}
      </div>
      <p className="text-sm text-slate-600 mb-4">{t("mfa.settings.description")}</p>

      {statusQuery.isLoading && (
        <div role="status" className="py-4">
          <Loader2 className="h-5 w-5 animate-spin text-slate-500" aria-label={t("common.loading")} />
        </div>
      )}

      {statusQuery.isError && (
        <p role="alert" className="text-sm text-red-700">
          {t("mfa.settings.loadFailed")}
        </p>
      )}

      {status && (
        <div className="space-y-4">
          {status.required_by_org && !status.enabled && (
            <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
              {t("mfa.settings.requiredByOrg")}
            </p>
          )}

          {status.enabled ? (
            <>
              <p className={`text-sm ${status.recovery_codes_remaining <= LOW_RECOVERY_CODES ? "text-amber-800" : "text-slate-600"}`}>
                {t("mfa.settings.codesRemaining", { count: status.recovery_codes_remaining })}
                {status.recovery_codes_remaining <= LOW_RECOVERY_CODES && ` ${t("mfa.settings.codesLow")}`}
              </p>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => setMode("regenerate")}
                  className="px-3 py-1.5 rounded-lg border border-slate-200 text-sm font-medium text-slate-700 hover:bg-slate-50"
                >
                  {t("mfa.settings.regenerate")}
                </button>
                <button
                  type="button"
                  onClick={() => setMode("disable")}
                  disabled={status.required_by_org}
                  aria-describedby={status.required_by_org ? "mfa-disable-blocked" : undefined}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-red-200 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 disabled:hover:bg-transparent"
                >
                  <ShieldOff className="h-4 w-4" aria-hidden="true" />
                  {t("mfa.settings.disable")}
                </button>
              </div>
              {status.required_by_org && (
                <p id="mfa-disable-blocked" className="text-xs text-slate-500">
                  {t("mfa.settings.disableBlocked")}
                </p>
              )}
            </>
          ) : (
            <button
              type="button"
              onClick={() => setMode("setup")}
              className="px-4 py-2 rounded-lg bg-slate-900 text-white text-sm font-semibold hover:bg-slate-800"
            >
              {t("mfa.settings.setUp")}
            </button>
          )}
        </div>
      )}

      {/* Set up */}
      <Modal
        open={mode === "setup"}
        onClose={() => {
          if (!showingCodes) closeModal();
        }}
        closeOnBackdrop={!showingCodes}
        hideCloseButton={showingCodes}
        title={setupStep === "codes" ? t("mfa.codes.title") : t("mfa.setup.title")}
        size="lg"
      >
        {mode === "setup" && (
          <MfaSetupWizard
            onStepChange={setSetupStep}
            onComplete={() => {
              closeModal();
              showSnackbar(t("mfa.settings.enabled"), { type: "success" });
            }}
          />
        )}
      </Modal>

      {/* Regenerate recovery codes */}
      <Modal
        open={mode === "regenerate"}
        onClose={() => {
          if (!showingCodes) closeModal();
        }}
        closeOnBackdrop={!showingCodes}
        hideCloseButton={showingCodes}
        title={newCodes ? t("mfa.codes.title") : t("mfa.settings.regenerate")}
        description={newCodes ? undefined : t("mfa.settings.regenerateDescription")}
      >
        {newCodes ? (
          <RecoveryCodesPanel codes={newCodes} onDone={closeModal} />
        ) : (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (code.length === 6) regenerateMutation.mutate();
            }}
          >
            <TotpCodeInput label={t("auth.mfa.codeLabel")} value={code} onChange={setCode} invalid={regenerateMutation.isError} />
            {regenerateMutation.isError && (
              <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
                {mutationError(regenerateMutation.error)}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={closeModal} className="px-3 py-2 text-sm text-slate-600 hover:text-slate-900">
                {t("common.cancel")}
              </button>
              <button
                type="submit"
                disabled={code.length !== 6 || regenerateMutation.isPending}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-slate-900 text-white text-sm font-semibold hover:bg-slate-800 disabled:opacity-50"
              >
                {regenerateMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                {t("mfa.settings.regenerateSubmit")}
              </button>
            </div>
          </form>
        )}
      </Modal>

      {/* Disable */}
      <Modal
        open={mode === "disable"}
        onClose={closeModal}
        role="alertdialog"
        title={t("mfa.settings.disableTitle")}
        description={t("mfa.settings.disableDescription")}
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (password && code.length === 6) disableMutation.mutate();
          }}
        >
          <div>
            <label htmlFor="mfa-disable-password" className="block text-xs font-medium text-slate-700 mb-1">
              {t("settingsPage.currentPassword")}
            </label>
            <input
              id="mfa-disable-password"
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={inputClass}
            />
          </div>
          <TotpCodeInput label={t("auth.mfa.codeLabel")} value={code} onChange={setCode} invalid={disableMutation.isError} />
          {disableMutation.isError && (
            <p role="alert" className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
              {mutationError(disableMutation.error)}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={closeModal} className="px-3 py-2 text-sm text-slate-600 hover:text-slate-900">
              {t("common.cancel")}
            </button>
            <button
              type="submit"
              disabled={!password || code.length !== 6 || disableMutation.isPending}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-red-600 text-white text-sm font-semibold hover:bg-red-700 disabled:opacity-50"
            >
              {disableMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
              {t("mfa.settings.disableSubmit")}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
