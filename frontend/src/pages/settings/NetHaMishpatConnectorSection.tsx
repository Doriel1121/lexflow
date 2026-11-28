import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Loader2, PlugZap } from "lucide-react";
import api from "../../services/api";
import { useSnackbar } from "../../context/SnackbarContext";
import { getApiErrorMessage } from "../../lib/apiError";
import { formatDateTimeIL } from "../../lib/datetime";

interface ConnectorStatus {
  enabled: boolean;
  adapter: { version: string; verified: boolean };
  devices: { id: number; device_label: string | null; paired_at: string | null; last_used_at: string | null; revoked: boolean; mine: boolean }[];
  court_cases: { id: number; case_number: string; court: string | null; title: string | null; case_id: number | null; source: string; last_synced_at: string | null }[];
}

interface CaseOption {
  id: number;
  title: string;
}

/**
 * Settings → נט המשפט: pair the LexFlow Connector extension (it works inside the lawyer's own
 * Net HaMishpat session — court credentials never reach LexFlow), see paired devices, and link
 * court case numbers to LexFlow cases so court documents and hearings route automatically.
 */
export function NetHaMishpatConnectorSection() {
  const { t, i18n } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const queryClient = useQueryClient();
  const [pairing, setPairing] = useState<{ code: string; expires_at: string } | null>(null);

  const status = useQuery({
    queryKey: ["connector", "netlaw", "status"],
    queryFn: async () => (await api.get<ConnectorStatus>("/v1/connector/netlaw/status")).data,
  });
  const cases = useQuery({
    queryKey: ["connector", "netlaw", "cases"],
    queryFn: async () => (await api.get<CaseOption[]>("/v1/cases/")).data,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["connector", "netlaw"] });

  const createCode = useMutation({
    mutationFn: async () => (await api.post("/v1/connector/netlaw/pairing-code")).data,
    onSuccess: (data) => setPairing(data),
    onError: (err) => showSnackbar(getApiErrorMessage(err, t("connector.codeFailed")), { type: "error" }),
  });
  const revoke = useMutation({
    mutationFn: async (id: number) => api.delete(`/v1/connector/netlaw/devices/${id}`),
    onSuccess: () => {
      showSnackbar(t("connector.revoked"), { type: "success" });
      refresh();
    },
    onError: (err) => showSnackbar(getApiErrorMessage(err, t("connector.revokeFailed")), { type: "error" }),
  });
  const linkCase = useMutation({
    mutationFn: async ({ linkId, caseId }: { linkId: number; caseId: number | null }) =>
      api.put(`/v1/connector/netlaw/court-cases/${linkId}`, { case_id: caseId }),
    onSuccess: () => {
      showSnackbar(t("connector.linked"), { type: "success" });
      refresh();
    },
    onError: (err) => showSnackbar(getApiErrorMessage(err, t("connector.linkFailed")), { type: "error" }),
  });

  const data = status.data;
  const devices = (data?.devices ?? []).filter((d) => !d.revoked);
  return (
    <div className="bg-white rounded-2xl p-6" aria-labelledby="connector-title">
      <div className="flex items-center gap-2">
        <PlugZap className="h-5 w-5 text-indigo-600" aria-hidden="true" />
        <h2 id="connector-title" className="text-lg font-semibold text-slate-900">{t("connector.title")}</h2>
      </div>
      <p className="mt-1 text-sm text-slate-600">{t("connector.description")}</p>

      {status.isLoading && <Loader2 className="mt-4 h-5 w-5 animate-spin text-slate-400" aria-label={t("common.loading")} />}

      {data && (
        <>
          {!data.enabled && <p className="mt-3 text-sm text-red-700">{t("connector.disabled")}</p>}
          <p className="mt-3 text-xs text-slate-500">
            {data.adapter.verified
              ? t("connector.adapterReady", { version: data.adapter.version })
              : t("connector.adapterCapture", { version: data.adapter.version })}
          </p>

          <div className="mt-4 rounded-xl border border-slate-100 p-4">
            <h3 className="text-sm font-semibold text-slate-900">{t("connector.pairTitle")}</h3>
            <ol className="mt-2 list-decimal ps-5 text-sm text-slate-600 space-y-1">
              <li>{t("connector.step1")}</li>
              <li>{t("connector.step2")}</li>
              <li>{t("connector.step3")}</li>
            </ol>
            {pairing ? (
              <p className="mt-3 text-sm text-slate-700">
                {t("connector.codeIs")}{" "}
                <code className="rounded bg-slate-100 px-2 py-1 text-base font-semibold tracking-wider" dir="ltr">{pairing.code}</code>{" "}
                <span className="text-xs text-slate-500">
                  {t("connector.codeExpires", { time: formatDateTimeIL(pairing.expires_at, i18n.language) })}
                </span>
              </p>
            ) : null}
            <button type="button" onClick={() => createCode.mutate()} disabled={createCode.isPending || !data.enabled}
              className="mt-3 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50">
              {t("connector.createCode")}
            </button>
          </div>

          <div className="mt-4">
            <h3 className="text-sm font-semibold text-slate-900">{t("connector.devicesTitle")}</h3>
            {devices.length === 0 ? (
              <p className="mt-1 text-sm text-slate-500">{t("connector.noDevices")}</p>
            ) : (
              <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-100">
                {devices.map((d) => (
                  <li key={d.id} className="flex items-center justify-between gap-3 px-4 py-2 text-sm">
                    <span>
                      {d.device_label || t("connector.device")}
                      <span className="ms-2 text-xs text-slate-500">
                        {d.last_used_at
                          ? t("connector.lastUsed", { time: formatDateTimeIL(d.last_used_at, i18n.language) })
                          : t("connector.neverUsed")}
                      </span>
                    </span>
                    <button type="button" onClick={() => revoke.mutate(d.id)} className="text-red-700 hover:underline">
                      {t("connector.revoke")}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="mt-4">
            <h3 className="text-sm font-semibold text-slate-900">{t("connector.courtCasesTitle")}</h3>
            <p className="text-xs text-slate-500">{t("connector.courtCasesHelp")}</p>
            {data.court_cases.length === 0 ? (
              <p className="mt-1 text-sm text-slate-500">{t("connector.noCourtCases")}</p>
            ) : (
              <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-100">
                {data.court_cases.map((c) => (
                  <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-sm">
                    <span dir="auto">
                      <span className="font-medium">{c.case_number}</span>
                      {c.court ? <span className="ms-2 text-xs text-slate-500">{c.court}</span> : null}
                    </span>
                    <select
                      value={c.case_id ?? ""}
                      onChange={(e) => linkCase.mutate({ linkId: c.id, caseId: e.target.value ? Number(e.target.value) : null })}
                      aria-label={t("connector.linkTo", { number: c.case_number })}
                      className="max-w-[16rem] rounded-md border border-slate-300 px-2 py-1 text-sm"
                    >
                      <option value="">{t("connector.notLinked")}</option>
                      {(cases.data ?? []).map((option) => (
                        <option key={option.id} value={option.id}>{option.title}</option>
                      ))}
                    </select>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export default NetHaMishpatConnectorSection;
