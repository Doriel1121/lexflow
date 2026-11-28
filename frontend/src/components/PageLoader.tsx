import { useTranslation } from "react-i18next";

/** Localized loading indicator used as the Suspense fallback for lazy routes. */
export function PageLoader({ fullScreen = false, label }: { fullScreen?: boolean; label?: string }) {
  const { t } = useTranslation();
  return (
    <div
      role="status"
      aria-live="polite"
      className={
        fullScreen
          ? "h-screen flex items-center justify-center bg-slate-50"
          : "flex items-center justify-center py-24"
      }
    >
      <div className="flex flex-col items-center gap-4">
        <div
          className="h-10 w-10 rounded-full border-4 border-slate-200 border-t-blue-600 animate-spin"
          aria-hidden="true"
        />
        <p className="text-slate-600 text-sm font-medium">{label ?? t("common.loading")}</p>
      </div>
    </div>
  );
}
