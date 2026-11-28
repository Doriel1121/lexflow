import { useTranslation } from "react-i18next";
import { AlertCircle, CheckCircle2, X } from "lucide-react";
import type { UploadItem } from "../../hooks/useDocumentUploads";

/** Per-file upload progress / errors. */
export function UploadProgressList({ items, onDismiss }: { items: UploadItem[]; onDismiss: (key: string) => void }) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  return (
    <ul className="space-y-2" aria-label={t("upload.listLabel")}>
      {items.map((item) => (
        <li
          key={item.key}
          className={`rounded-lg border px-3 py-2 text-sm ${
            item.status === "error"
              ? "border-red-200 bg-red-50"
              : item.status === "done"
                ? "border-emerald-200 bg-emerald-50"
                : "border-slate-200 bg-white"
          }`}
        >
          <div className="flex items-center gap-2">
            {item.status === "error" && <AlertCircle className="h-4 w-4 text-red-600 shrink-0" aria-hidden="true" />}
            {item.status === "done" && <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" aria-hidden="true" />}
            <span className="flex-1 min-w-0 truncate font-medium text-slate-800" dir="auto">
              {item.name}
            </span>
            {item.status === "uploading" && (
              <span className="text-xs text-slate-600 tabular-nums">{item.progress}%</span>
            )}
            {item.status !== "uploading" && (
              <button
                type="button"
                onClick={() => onDismiss(item.key)}
                aria-label={t("upload.dismiss", { name: item.name })}
                className="p-1 rounded text-slate-500 hover:text-slate-800 hover:bg-white/60"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
          {item.status === "uploading" && (
            <div
              className="mt-2 h-1.5 w-full rounded-full bg-slate-200 overflow-hidden"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={item.progress}
              aria-label={t("upload.progressLabel", { name: item.name })}
            >
              <div className="h-full bg-primary transition-all duration-200" style={{ width: `${item.progress}%` }} />
            </div>
          )}
          {item.status === "error" && item.error && (
            <p className="mt-1 text-xs text-red-700" role="alert" dir="auto">
              {item.error}
            </p>
          )}
        </li>
      ))}
    </ul>
  );
}
