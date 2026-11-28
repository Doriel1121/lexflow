import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Mail } from "lucide-react";
import api from "../../services/api";
import { cn } from "../../lib/utils";

/** The firm's inbound address (court and client mail forwarded here reaches Intake), or null. */
export function useInboundAddress(): string | null {
  const { data } = useQuery({
    queryKey: ["email", "inbound-address"],
    queryFn: async () => {
      const { data: configs } = await api.get<{ inbound_slug?: string | null; is_active?: boolean }[]>("/v1/email/");
      const slug = configs.find((c) => c.is_active && c.inbound_slug)?.inbound_slug;
      return slug ? `${slug}@inbound.lexflow.app` : null;
    },
    staleTime: 5 * 60_000,
    retry: false,
  });
  return data ?? null;
}

/** The inbound address as a chip: one click copies it. */
export function InboundAddress({ address, className }: { address: string; className?: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={() => {
        void navigator.clipboard?.writeText(address).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1800);
        });
      }}
      title={t("emailIntake.copyAddress")}
      className={cn(
        "inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600 hover:bg-slate-50 transition-colors",
        className,
      )}
    >
      <Mail className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
      <span>{t("emailIntake.forwardTo")}</span>
      <span className="font-mono text-slate-800" dir="ltr">{address}</span>
      <span className="font-semibold text-primary-800">{copied ? t("emailIntake.copied") : t("emailIntake.copy")}</span>
    </button>
  );
}
