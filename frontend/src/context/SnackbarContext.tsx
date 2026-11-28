import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  ReactNode,
} from "react";
import { useTranslation } from "react-i18next";

type SnackbarType = "success" | "error" | "info" | "warning";

interface SnackbarOptions {
  type?: SnackbarType;
  duration?: number;
}

interface SnackbarState {
  open: boolean;
  message: string;
  type: SnackbarType;
  /** Bumped on every show so repeated identical messages are re-announced. */
  id: number;
}

interface SnackbarContextValue {
  showSnackbar: (message: string, options?: SnackbarOptions) => void;
  hideSnackbar: () => void;
}

const SnackbarContext = createContext<SnackbarContextValue | undefined>(
  undefined
);

export const SnackbarProvider = ({ children }: { children: ReactNode }) => {
  const [snackbar, setSnackbar] = useState<SnackbarState | null>(null);
  const timerRef = useRef<number | null>(null);
  const idRef = useRef(0);

  const hideSnackbar = useCallback(() => {
    setSnackbar((prev) => (prev ? { ...prev, open: false } : null));
  }, []);

  const showSnackbar = useCallback(
    (message: string, options?: SnackbarOptions) => {
      const type = options?.type ?? "info";
      // Errors stay a little longer so they can be read.
      const duration = options?.duration ?? (type === "error" ? 6000 : 4000);

      idRef.current += 1;
      setSnackbar({ open: true, message, type, id: idRef.current });

      if (timerRef.current) window.clearTimeout(timerRef.current);
      timerRef.current = duration > 0 ? window.setTimeout(hideSnackbar, duration) : null;
    },
    [hideSnackbar]
  );

  useEffect(() => () => {
    if (timerRef.current) window.clearTimeout(timerRef.current);
  }, []);

  // Stable value: consumers don't re-render when a toast appears.
  const value = useMemo(
    () => ({ showSnackbar, hideSnackbar }),
    [showSnackbar, hideSnackbar],
  );

  const isError = snackbar?.type === "error";

  return (
    <SnackbarContext.Provider value={value}>
      {children}
      {/* Live regions are always mounted so screen readers pick up changes. */}
      <div
        aria-live="polite"
        role="status"
        className="fixed bottom-4 inset-x-0 z-[70] flex justify-center px-4 pointer-events-none"
      >
        {snackbar && snackbar.open && !isError && (
          <SnackbarToast key={snackbar.id} snackbar={snackbar} onClose={hideSnackbar} />
        )}
      </div>
      <div
        aria-live="assertive"
        role="alert"
        className="fixed bottom-4 inset-x-0 z-[70] flex justify-center px-4 pointer-events-none"
      >
        {snackbar && snackbar.open && isError && (
          <SnackbarToast key={snackbar.id} snackbar={snackbar} onClose={hideSnackbar} />
        )}
      </div>
    </SnackbarContext.Provider>
  );
};

function SnackbarToast({ snackbar, onClose }: { snackbar: SnackbarState; onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <div
      className={`pointer-events-auto max-w-lg px-4 py-3 rounded-lg shadow-lg text-sm text-white flex items-center gap-3 ${
        snackbar.type === "success"
          ? "bg-emerald-700"
          : snackbar.type === "error"
          ? "bg-red-700"
          : snackbar.type === "warning"
          ? "bg-amber-700"
          : "bg-slate-800"
      }`}
    >
      <span className="flex-1">{snackbar.message}</span>
      <button
        type="button"
        onClick={onClose}
        aria-label={t("common.close")}
        className="shrink-0 rounded px-1 text-white/80 hover:text-white"
      >
        <span aria-hidden="true">×</span>
      </button>
    </div>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export const useSnackbar = (): SnackbarContextValue => {
  const ctx = useContext(SnackbarContext);
  if (!ctx) {
    throw new Error("useSnackbar must be used within a SnackbarProvider");
  }
  return ctx;
};
