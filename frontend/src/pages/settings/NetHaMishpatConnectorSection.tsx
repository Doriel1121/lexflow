import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { CheckCircle2, ChevronDown, Download, Loader2, PlugZap, RefreshCw, Scale } from "lucide-react";
import api from "../../services/api";
import { InboundAddress, useInboundAddress } from "../../components/intake/InboundAddress";
import { detectBrowser, type BrowserKind } from "../../lib/browser";
import { CONNECTOR_STORE_URLS } from "../../lib/config";
import { useSnackbar } from "../../context/SnackbarContext";
import { getApiErrorMessage } from "../../lib/apiError";
import { formatDateTimeIL } from "../../lib/datetime";
import { cn } from "../../lib/utils";

interface CourtCase {
  id: number;
  case_number: string;
  court: string | null;
  title: string | null;
  case_id: number | null;
  source: string;
  last_synced_at: string | null;
  suggested_case: { case_id: number; title: string; confidence: string } | null;
}

interface ConnectorStatus {
  enabled: boolean;
  adapter: { version: string; verified: boolean };
  devices: { id: number; device_label: string | null; paired_at: string | null; last_used_at: string | null; revoked: boolean; mine: boolean }[];
  court_cases: CourtCase[];
}

interface CaseOption {
  id: number;
  title: string;
}

type Extension = { installed: boolean; paired: boolean };

/**
 * Talks to the LexFlow Connector extension through its bridge on this page. The page only
 * hands over a one-time code created with the lawyer's own session; the extension picks the
 * API address itself and never returns its token.
 */
function useConnectorExtension() {
  const [extension, setExtension] = useState<Extension>({ installed: false, paired: false });
  const pending = useRef<((result: { paired: boolean; error?: string }) => void) | null>(null);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== window || event.origin !== window.location.origin) return;
      const data = event.data;
      if (!data || data.source !== "lexflow-connector") return;
      if (data.type === "ready") {
        setExtension((prev) => ({ installed: true, paired: data.paired ?? prev.paired }));
      }
      if (data.type === "pair-result" && pending.current) {
        pending.current({ paired: !!data.paired, error: data.error });
        pending.current = null;
      }
    };
    window.addEventListener("message", onMessage);
    window.postMessage({ source: "lexflow-app", type: "ping" }, window.location.origin);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  const connect = useCallback(
    (code: string) =>
      new Promise<{ paired: boolean; error?: string }>((resolve) => {
        pending.current = resolve;
        window.postMessage({ source: "lexflow-app", type: "pair", code }, window.location.origin);
        window.setTimeout(() => {
          if (pending.current === resolve) {
            pending.current = null;
            resolve({ paired: false, error: "timeout" });
          }
        }, 15000);
      }).then((result) => {
        if (result.paired) setExtension({ installed: true, paired: true });
        return result;
      }),
    [],
  );

  return { extension, connect };
}

/**
 * What to do when the extension isn't in this browser — depends on the browser. Chrome and
 * Edge get the install link (a freshly installed extension only reaches pages loaded after
 * it, hence "check again" reloads). Firefox, Safari and phones can't run it, so they get the
 * way that works anywhere: forwarding the court's emails to the firm's inbound address.
 */
function InstallHint({ browser }: { browser: BrowserKind }) {
  const { t } = useTranslation();
  const inboundAddress = useInboundAddress();
  const name = t(`connector.browsers.${browser}`, { defaultValue: browser });

  const forwarding = inboundAddress && (
    <div className="mt-3">
      <p className="text-slate-600">{t("connector.install.forwardMeanwhile")}</p>
      <InboundAddress address={inboundAddress} className="mt-2 max-w-full flex-wrap" />
    </div>
  );

  if (browser === "chrome" || browser === "edge") {
    const storeUrl = CONNECTOR_STORE_URLS[browser];
    return (
      <div className="text-sm">
        <p className="font-medium text-slate-900">{t("connector.install.title", { browser: name })}</p>
        <p className="mt-1 text-slate-600">{storeUrl ? t("connector.install.then") : t("connector.install.notPublished")}</p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {storeUrl && (
            <a
              href={storeUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-2 rounded-lg bg-primary-800 px-4 py-2 text-sm font-semibold text-white hover:bg-primary-900"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              {t("connector.install.button")}
            </a>
          )}
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            {t("connector.install.checkAgain")}
          </button>
        </div>
      </div>
    );
  }

  if (browser === "firefox" || browser === "safari" || browser === "mobile") {
    const mobile = browser === "mobile";
    return (
      <div className="text-sm">
        <p className="font-medium text-slate-900">
          {mobile ? t("connector.install.mobileTitle") : t("connector.install.unsupportedTitle", { browser: name })}
        </p>
        <p className="mt-1 text-slate-600">{mobile ? t("connector.install.mobileText") : t("connector.install.unsupportedText")}</p>
        {forwarding}
      </div>
    );
  }

  return (
    <div className="text-sm text-slate-700">
      <p className="font-medium text-slate-900">{t("connector.notInstalled")}</p>
      <p className="mt-1 text-slate-600">{t("connector.installHint")}</p>
      {forwarding}
    </div>
  );
}

/**
 * Settings → נט המשפט. Connect this browser in one click (the extension works inside the
 * lawyer's own Net HaMishpat session — court credentials never reach LexFlow), see connected
 * browsers, and link the court cases LexFlow could not match by itself.
 */
export function NetHaMishpatConnectorSection() {
  const { t, i18n } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const queryClient = useQueryClient();
  const { extension, connect } = useConnectorExtension();
  const browser = useMemo(() => detectBrowser(), []);
  const [pairing, setPairing] = useState<{ code: string; expires_at: string } | null>(null);
  const [showCode, setShowCode] = useState(false);
  const [showLinked, setShowLinked] = useState(false);

  const status = useQuery({
    queryKey: ["connector", "netlaw", "status"],
    queryFn: async () => (await api.get<ConnectorStatus>("/v1/connector/netlaw/status")).data,
  });
  const cases = useQuery({
    queryKey: ["connector", "netlaw", "cases"],
    queryFn: async () => (await api.get<CaseOption[]>("/v1/cases/")).data,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["connector", "netlaw"] });

  const oneClick = useMutation({
    mutationFn: async () => {
      const { code } = (await api.post("/v1/connector/netlaw/pairing-code")).data as { code: string };
      const result = await connect(code);
      if (!result.paired) throw new Error(result.error || "pairing failed");
    },
    onSuccess: () => {
      showSnackbar(t("connector.connectedToast"), { type: "success" });
      refresh();
    },
    onError: () => showSnackbar(t("connector.connectFailed"), { type: "error" }),
  });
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
  const unlinked = (data?.court_cases ?? []).filter((c) => !c.case_id);
  const linked = (data?.court_cases ?? []).filter((c) => c.case_id);
  const connectedHere = extension.paired;

  const caseSelect = (c: CourtCase) => (
    <select
      value={c.case_id ?? ""}
      onChange={(e) => linkCase.mutate({ linkId: c.id, caseId: e.target.value ? Number(e.target.value) : null })}
      aria-label={t("connector.linkTo", { number: c.case_number })}
      className="max-w-[16rem] rounded-md border border-slate-300 bg-white px-2 py-1 text-sm"
    >
      <option value="">{t("connector.notLinked")}</option>
      {(cases.data ?? []).map((option) => (
        <option key={option.id} value={option.id}>{option.title}</option>
      ))}
    </select>
  );

  return (
    <section className="bg-white rounded-2xl p-6" aria-labelledby="connector-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <PlugZap className="h-5 w-5 text-primary-700" aria-hidden="true" />
            <h2 id="connector-title" className="text-lg font-semibold text-slate-900">{t("connector.title")}</h2>
          </div>
          <p className="mt-1 max-w-2xl text-sm text-slate-600">{t("connector.description")}</p>
        </div>
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold",
            connectedHere ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-slate-200 bg-slate-50 text-slate-600",
          )}
        >
          <span className={cn("h-1.5 w-1.5 rounded-full", connectedHere ? "bg-emerald-500" : "bg-slate-400")} aria-hidden="true" />
          {connectedHere ? t("connector.statusConnected") : t("connector.statusNotConnected")}
        </span>
      </div>

      {status.isLoading && <Loader2 className="mt-4 h-5 w-5 animate-spin text-slate-400" aria-label={t("common.loading")} />}

      {data && (
        <>
          {!data.enabled && <p className="mt-3 text-sm text-red-700">{t("connector.disabled")}</p>}

          {/* Connect this browser — one click when the extension is installed */}
          <div className="mt-5 rounded-xl border border-slate-200 bg-slate-50/60 p-4">
            {connectedHere ? (
              <p className="flex items-center gap-2 text-sm font-medium text-emerald-800">
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                {t("connector.connected")}
              </p>
            ) : extension.installed ? (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm text-slate-700">{t("connector.readyToConnect")}</p>
                <button
                  type="button"
                  onClick={() => oneClick.mutate()}
                  disabled={oneClick.isPending || !data.enabled}
                  className="inline-flex items-center gap-2 rounded-lg bg-primary-800 px-4 py-2 text-sm font-semibold text-white hover:bg-primary-900 disabled:opacity-50"
                >
                  {oneClick.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  {oneClick.isPending ? t("connector.connecting") : t("connector.connectBrowser")}
                </button>
              </div>
            ) : (
              <InstallHint browser={browser} />
            )}
            <p className="mt-3 text-xs text-slate-500">
              {data.adapter.verified
                ? t("connector.adapterReady", { version: data.adapter.version })
                : t("connector.adapterCapture", { version: data.adapter.version })}
            </p>

            {!connectedHere && browser !== "mobile" && (
              <div className="mt-3 border-t border-slate-200 pt-3">
                <button
                  type="button"
                  onClick={() => setShowCode((open) => !open)}
                  aria-expanded={showCode}
                  className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
                >
                  <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", showCode && "rotate-180")} aria-hidden="true" />
                  {t("connector.withCode")}
                </button>
                {showCode && (
                  <div className="mt-2">
                    <ol className="list-decimal ps-5 text-sm text-slate-600 space-y-1">
                      <li>{t("connector.step2")}</li>
                      <li>{t("connector.step3")}</li>
                    </ol>
                    {pairing && (
                      <p className="mt-3 text-sm text-slate-700">
                        {t("connector.codeIs")}{" "}
                        <code className="rounded bg-white px-2 py-1 text-base font-semibold tracking-wider ring-1 ring-slate-200" dir="ltr">
                          {pairing.code}
                        </code>{" "}
                        <span className="text-xs text-slate-500">
                          {t("connector.codeExpires", { time: formatDateTimeIL(pairing.expires_at, i18n.language) })}
                        </span>
                      </p>
                    )}
                    <button
                      type="button"
                      onClick={() => createCode.mutate()}
                      disabled={createCode.isPending || !data.enabled}
                      className="mt-3 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                    >
                      {t("connector.createCode")}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Court cases that need a person: LexFlow could not match them by number */}
          <div className="mt-6">
            <h3 className="text-sm font-semibold text-slate-900">{t("connector.needsLinking", { count: unlinked.length })}</h3>
            <p className="text-xs text-slate-500">{t("connector.courtCasesHelp")}</p>
            {unlinked.length === 0 ? (
              <p className="mt-2 text-sm text-slate-500">{t("connector.allLinked")}</p>
            ) : (
              <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-200">
                {unlinked.map((c) => (
                  <li key={c.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm">
                    <span className="min-w-0">
                      <span className="flex items-center gap-2 font-medium text-slate-900" dir="auto">
                        <Scale className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
                        {c.case_number}
                      </span>
                      <span className="block text-xs text-slate-500" dir="auto">
                        {[c.court, c.title].filter(Boolean).join(" · ")}
                      </span>
                    </span>
                    <span className="flex flex-wrap items-center gap-2">
                      {c.suggested_case && (
                        <button
                          type="button"
                          onClick={() => linkCase.mutate({ linkId: c.id, caseId: c.suggested_case!.case_id })}
                          className="rounded-lg bg-primary-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-primary-900"
                        >
                          <span dir="auto">{t("connector.linkSuggested", { title: c.suggested_case.title })}</span>
                        </button>
                      )}
                      {caseSelect(c)}
                    </span>
                  </li>
                ))}
              </ul>
            )}

            {linked.length > 0 && (
              <div className="mt-3">
                <button
                  type="button"
                  onClick={() => setShowLinked((open) => !open)}
                  aria-expanded={showLinked}
                  className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
                >
                  <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", showLinked && "rotate-180")} aria-hidden="true" />
                  {t("connector.linkedCases", { count: linked.length })}
                </button>
                {showLinked && (
                  <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-200">
                    {linked.map((c) => (
                      <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-sm">
                        <span dir="auto">
                          <span className="font-medium">{c.case_number}</span>
                          {c.court ? <span className="ms-2 text-xs text-slate-500">{c.court}</span> : null}
                        </span>
                        {caseSelect(c)}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>

          {/* Connected browsers */}
          <div className="mt-6">
            <h3 className="text-sm font-semibold text-slate-900">{t("connector.devicesTitle")}</h3>
            {devices.length === 0 ? (
              <p className="mt-1 text-sm text-slate-500">{t("connector.noDevices")}</p>
            ) : (
              <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-200">
                {devices.map((d) => (
                  <li key={d.id} className="flex items-center justify-between gap-3 px-4 py-2 text-sm">
                    <span>
                      <span dir="auto">{d.device_label || t("connector.device")}</span>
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
        </>
      )}
    </section>
  );
}

export default NetHaMishpatConnectorSection;
