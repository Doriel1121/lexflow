import { useId } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Building2, Loader2 } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { useSnackbar } from "../../context/SnackbarContext";
import { useConfirm } from "../../context/ConfirmContext";
import {
  AI_POLICIES,
  getMfaStatus,
  getOrganizationSecurity,
  setOrganizationAiPolicy,
  setOrganizationRequireMfa,
  type AiProcessingPolicy,
  type OrganizationSecurity,
} from "../../services/auth";
import { queryKeys } from "../../lib/queryClient";
import { getApiErrorMessage } from "../../lib/apiError";
import { MFA_SETUP_PATH } from "../../lib/mfa";

/** Settings → firm "Security" card (org admins): require MFA + AI data policy. */
export function OrgSecurityCard() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const { showSnackbar } = useSnackbar();
  const { confirm } = useConfirm();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const policyGroupId = useId();
  const orgId = user?.organization?.id;
  const orgKey = queryKeys.organization(orgId);

  const orgQuery = useQuery({
    queryKey: orgKey,
    queryFn: () => getOrganizationSecurity(orgId as number),
    enabled: orgId !== undefined,
  });
  const myMfaQuery = useQuery({ queryKey: queryKeys.mfaStatus, queryFn: getMfaStatus });

  const patchCache = (patch: Partial<OrganizationSecurity>) =>
    queryClient.setQueryData<OrganizationSecurity>(orgKey, (old) => (old ? { ...old, ...patch } : old));

  const mfaMutation = useMutation({
    mutationFn: (requireMfa: boolean) => setOrganizationRequireMfa(orgId as number, requireMfa),
    onSuccess: (requireMfa) => {
      patchCache({ require_mfa: requireMfa });
      void queryClient.invalidateQueries({ queryKey: queryKeys.mfaStatus });
      showSnackbar(requireMfa ? t("orgSecurity.mfaRequiredOn") : t("orgSecurity.mfaRequiredOff"), { type: "success" });
      // The admin is now subject to the policy too.
      if (requireMfa && myMfaQuery.data && !myMfaQuery.data.enabled) {
        navigate(`${MFA_SETUP_PATH}?next=${encodeURIComponent("/settings")}`, { replace: true });
      }
    },
    onError: (err) => showSnackbar(getApiErrorMessage(err, t("orgSecurity.saveFailed")), { type: "error" }),
  });

  const policyMutation = useMutation({
    mutationFn: (policy: AiProcessingPolicy) => setOrganizationAiPolicy(orgId as number, policy),
    onSuccess: (policy) => {
      patchCache({ ai_processing_policy: policy });
      showSnackbar(t("orgSecurity.policySaved"), { type: "success" });
    },
    onError: (err) => showSnackbar(getApiErrorMessage(err, t("orgSecurity.saveFailed")), { type: "error" }),
  });

  if (orgId === undefined) return null;

  const org = orgQuery.data;

  const toggleRequireMfa = async () => {
    if (!org || mfaMutation.isPending) return;
    const next = !org.require_mfa;
    if (next) {
      const selfNotEnrolled = myMfaQuery.data ? !myMfaQuery.data.enabled : false;
      const ok = await confirm(
        selfNotEnrolled ? t("orgSecurity.requireMfaConfirmSelf") : t("orgSecurity.requireMfaConfirm"),
        { variant: "info", confirmLabel: t("orgSecurity.requireMfaEnable") },
      );
      if (!ok) return;
    }
    mfaMutation.mutate(next);
  };

  return (
    <div className="bg-white rounded-2xl p-6 border-2 border-indigo-50">
      <div className="flex items-center gap-3 mb-2">
        <Building2 className="h-5 w-5 text-slate-500" aria-hidden="true" />
        <h2 className="font-semibold text-slate-700">{t("orgSecurity.title")}</h2>
      </div>
      <p className="text-sm text-slate-600 mb-5">{t("orgSecurity.description")}</p>

      {orgQuery.isLoading && (
        <div role="status" className="py-4">
          <Loader2 className="h-5 w-5 animate-spin text-slate-500" aria-label={t("common.loading")} />
        </div>
      )}
      {orgQuery.isError && (
        <p role="alert" className="text-sm text-red-700">
          {t("orgSecurity.loadFailed")}
        </p>
      )}

      {org && (
        <div className="space-y-6">
          {/* Require MFA */}
          <div className="flex items-start justify-between gap-4">
            <div>
              <p id="org-require-mfa-label" className="text-sm font-semibold text-slate-800">
                {t("orgSecurity.requireMfa")}
              </p>
              <p id="org-require-mfa-desc" className="text-xs text-slate-600 mt-1 max-w-md">
                {t("orgSecurity.requireMfaDescription")}
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={org.require_mfa}
              aria-labelledby="org-require-mfa-label"
              aria-describedby="org-require-mfa-desc"
              disabled={mfaMutation.isPending}
              onClick={() => void toggleRequireMfa()}
              className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors disabled:opacity-50 ${org.require_mfa ? "bg-emerald-500" : "bg-slate-300"}`}
            >
              <span
                aria-hidden="true"
                className={`inline-block h-4 w-4 rounded-full bg-white shadow transition-transform ${org.require_mfa ? "translate-x-6 rtl:-translate-x-6" : "translate-x-1 rtl:-translate-x-1"}`}
              />
            </button>
          </div>

          {/* AI data policy */}
          <fieldset aria-describedby={`${policyGroupId}-desc`} disabled={policyMutation.isPending}>
            <legend className="text-sm font-semibold text-slate-800">{t("orgSecurity.aiPolicy.title")}</legend>
            <p id={`${policyGroupId}-desc`} className="text-xs text-slate-600 mt-1 mb-3">
              {t("orgSecurity.aiPolicy.description")}
            </p>
            <div className="space-y-2">
              {AI_POLICIES.map((policy) => {
                const id = `${policyGroupId}-${policy}`;
                const checked = org.ai_processing_policy === policy;
                return (
                  <label
                    key={policy}
                    htmlFor={id}
                    className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition-colors ${checked ? "border-indigo-300 bg-indigo-50/60" : "border-slate-200 hover:bg-slate-50"}`}
                  >
                    <input
                      id={id}
                      type="radio"
                      name={`${policyGroupId}-policy`}
                      value={policy}
                      checked={checked}
                      onChange={() => {
                        if (!checked) policyMutation.mutate(policy);
                      }}
                      className="mt-1 h-4 w-4"
                    />
                    <span>
                      <span className="block text-sm font-medium text-slate-800">
                        {t(`orgSecurity.aiPolicy.${policy}.label`)}
                      </span>
                      <span className="block text-xs text-slate-600 mt-0.5">
                        {t(`orgSecurity.aiPolicy.${policy}.description`)}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>
            {policyMutation.isPending && (
              <p role="status" className="mt-2 text-xs text-slate-500">
                {t("orgSecurity.saving")}
              </p>
            )}
          </fieldset>
        </div>
      )}
    </div>
  );
}
