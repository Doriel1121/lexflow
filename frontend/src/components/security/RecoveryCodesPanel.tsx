import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, CheckCheck, Copy, Download } from "lucide-react";
import { formatDateTimeIL } from "../../lib/datetime";

interface RecoveryCodesPanelProps {
  codes: string[];
  /** Called once the user confirms they saved the codes. */
  onDone: () => void;
  doneLabel?: string;
}

/** Shows freshly issued recovery codes ONCE, with copy / download and an "I saved them" gate. */
export function RecoveryCodesPanel({ codes, onDone, doneLabel }: RecoveryCodesPanelProps) {
  const { t, i18n } = useTranslation();
  const checkboxId = useId();
  const [saved, setSaved] = useState(false);
  const [copied, setCopied] = useState(false);

  const fileText = [
    t("mfa.codes.fileHeader"),
    formatDateTimeIL(new Date().toISOString(), i18n.language),
    "",
    ...codes,
    "",
    t("mfa.codes.fileFooter"),
    "",
  ].join("\n");

  const copyAll = async () => {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked — the user can still download or write them down */
    }
  };

  const download = () => {
    const blob = new Blob([fileText], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "lexflow-recovery-codes.txt";
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <div className="space-y-4">
      <div role="note" className="flex gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
        <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
        <p>{t("mfa.codes.warning")}</p>
      </div>

      <ul
        dir="ltr"
        aria-label={t("mfa.codes.listLabel")}
        className="grid grid-cols-2 gap-2 rounded-xl border border-slate-200 bg-slate-50 p-4 font-mono text-sm text-slate-800"
      >
        {codes.map((code) => (
          <li key={code} className="text-center tracking-wider select-all">
            {code}
          </li>
        ))}
      </ul>

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => void copyAll()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          {copied ? <CheckCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
          {copied ? t("settingsPage.copied") : t("mfa.codes.copyAll")}
        </button>
        <button
          type="button"
          onClick={download}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          <Download className="h-4 w-4" aria-hidden="true" />
          {t("mfa.codes.download")}
        </button>
      </div>

      <div className="flex items-start gap-2">
        <input
          id={checkboxId}
          type="checkbox"
          checked={saved}
          onChange={(e) => setSaved(e.target.checked)}
          className="mt-0.5 h-4 w-4 rounded border-slate-300"
        />
        <label htmlFor={checkboxId} className="text-sm text-slate-700">
          {t("mfa.codes.savedConfirm")}
        </label>
      </div>

      <button
        type="button"
        disabled={!saved}
        onClick={onDone}
        className="w-full rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
      >
        {doneLabel ?? t("mfa.codes.done")}
      </button>
    </div>
  );
}
