import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { Search, ShieldAlert, ShieldCheck, Loader2 } from "lucide-react";
import api from "../../services/api";

interface RiskDetails {
  query: string;
  auto_fill_name?: string;
  auto_fill_address?: string;
  is_high_risk: boolean;
  warnings: string[];
  local_risk?: {
    is_high_risk: boolean;
    status: string;
    risk_reason?: string;
  };
  global_risk?: {
    is_high_risk: boolean;
    risk_reason?: string;
  };
}

/** What a finished check hands to the form: what to fill in and the risk verdict. */
export interface EntityCheck {
  name?: string;
  address?: string;
  isHighRisk: boolean;
  /** The reasons behind a high-risk verdict, ready to keep with the client. */
  riskNotes: string;
}

interface EntityVerificationProps {
  onVerified: (check: EntityCheck) => void;
}

/**
 * Checks an entity (Israeli company number or name) against the local registry and the
 * international sanctions lists, fills in what it found, and always reports the verdict —
 * a high-risk entity must never reach the form as "cleared".
 */
export const EntityVerification: React.FC<EntityVerificationProps> = ({ onVerified }) => {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [result, setResult] = useState<RiskDetails | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleVerify = async () => {
    if (!query.trim()) return;

    setVerifying(true);
    setResult(null);
    setError(null);

    try {
      const { data: details } = await api.get<RiskDetails>(`/v1/risk/verify?query=${encodeURIComponent(query)}`);
      setResult(details);
      const reasons = [
        ...(details.warnings ?? []),
        details.local_risk?.risk_reason ? `${t("clients.verify.localAlert")}: ${details.local_risk.risk_reason}` : null,
        details.global_risk?.risk_reason ? `${t("clients.verify.globalAlert")}: ${details.global_risk.risk_reason}` : null,
      ].filter(Boolean);
      onVerified({
        name: details.auto_fill_name,
        address: details.auto_fill_address,
        isHighRisk: !!details.is_high_risk,
        riskNotes: reasons.join(" | "),
      });
    } catch {
      setError(t("clients.verify.failed"));
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="space-y-4 mb-6 border border-slate-200 rounded-xl p-5 bg-slate-50/50">
      <div className="flex flex-col space-y-1.5 mb-2">
        <h3 className="text-sm font-semibold text-slate-800">{t("clients.verify.title")}</h3>
        <p className="text-xs text-slate-500">{t("clients.verify.help")}</p>
      </div>

      <div className="flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <div className="absolute inset-y-0 start-0 ps-3 flex items-center pointer-events-none">
            <Search className="h-4 w-4 text-slate-400" aria-hidden="true" />
          </div>
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault(); // don't submit the surrounding form
                void handleVerify();
              }
            }}
            aria-label={t("clients.verify.title")}
            className="w-full ps-9 pe-3 py-2.5 border border-slate-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary/50 focus:border-primary text-sm bg-white"
            placeholder={t("clients.entitySearchPlaceholder")}
            dir="auto"
          />
        </div>
        <button
          type="button"
          onClick={handleVerify}
          disabled={verifying || !query.trim()}
          className="px-4 py-2.5 bg-slate-800 text-white rounded-xl text-sm font-medium hover:bg-slate-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2 whitespace-nowrap"
        >
          {verifying && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
          {t("clients.verify.button")}
        </button>
      </div>

      {error && <div className="text-xs text-red-600 font-medium" role="alert">{error}</div>}

      {result && (
        <div aria-live="polite">
          {!result.is_high_risk ? (
            <div className="bg-emerald-50 border border-emerald-200 rounded-lg p-3 flex gap-3 text-emerald-800 text-sm">
              <ShieldCheck className="h-5 w-5 text-emerald-500 shrink-0" aria-hidden="true" />
              <div>
                <p className="font-medium">{t("clients.verify.passed")}</p>
                {result.auto_fill_name && (
                  <p className="text-emerald-700 text-xs mt-1" dir="auto">
                    {t("clients.verify.found", { name: result.auto_fill_name })}
                  </p>
                )}
              </div>
            </div>
          ) : (
            <div className="bg-red-50 border border-red-200 rounded-lg p-3 flex gap-3 text-red-900 text-sm">
              <ShieldAlert className="h-5 w-5 text-red-600 shrink-0 mt-0.5" aria-hidden="true" />
              <div className="space-y-2">
                <p className="font-bold text-red-700">{t("clients.verify.highRisk")}</p>

                {result.local_risk?.is_high_risk && (
                  <div className="text-xs bg-red-100/50 p-2 rounded" dir="auto">
                    <span className="font-semibold block mb-0.5">{t("clients.verify.localAlert")}</span>
                    {t("clients.verify.localStatus", { status: result.local_risk.status })}{" "}
                    {result.local_risk.risk_reason}
                  </div>
                )}

                {result.global_risk?.is_high_risk && (
                  <div className="text-xs bg-red-100/50 p-2 rounded" dir="auto">
                    <span className="font-semibold block mb-0.5">{t("clients.verify.globalAlert")}</span>
                    {result.global_risk.risk_reason}
                  </div>
                )}

                {!result.local_risk?.is_high_risk && !result.global_risk?.is_high_risk && (
                  <div className="text-xs" dir="auto">
                    {t("clients.verify.manualReview")} {(result.warnings ?? []).join(", ")}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
