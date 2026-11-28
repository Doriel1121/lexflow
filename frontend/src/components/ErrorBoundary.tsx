import { Component, type ErrorInfo, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, RotateCw } from "lucide-react";
import { reportError } from "../lib/monitoring";
import { getRequestId } from "../lib/apiError";

interface Props {
  children: ReactNode;
  /** "root" renders a full-screen fallback; "route" renders inside the layout. */
  variant?: "root" | "route";
}

interface State {
  error: unknown;
  hasError: boolean;
}

function ErrorFallback({ error, variant }: { error: unknown; variant: "root" | "route" }) {
  const { t } = useTranslation();
  const requestId = getRequestId(error);
  return (
    <div
      role="alert"
      className={
        variant === "root"
          ? "min-h-screen flex items-center justify-center bg-slate-50 p-4"
          : "flex items-center justify-center py-16 px-4"
      }
    >
      <div className="max-w-md w-full bg-white border border-slate-200 rounded-2xl shadow-sm p-8 text-center">
        <div className="mx-auto mb-4 h-12 w-12 rounded-full bg-red-100 text-red-600 flex items-center justify-center">
          <AlertTriangle className="h-6 w-6" aria-hidden="true" />
        </div>
        <h1 className="text-xl font-bold text-slate-900">{t("errors.boundaryTitle")}</h1>
        <p className="mt-2 text-sm text-slate-600 leading-relaxed">{t("errors.boundaryBody")}</p>
        {requestId && (
          <p className="mt-3 text-xs text-slate-600 font-mono" dir="ltr">
            {t("errors.reference", { id: requestId })}
          </p>
        )}
        <div className="mt-6 flex flex-col sm:flex-row gap-3 justify-center">
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-slate-900 text-white text-sm font-semibold hover:bg-slate-800"
          >
            <RotateCw className="h-4 w-4" aria-hidden="true" />
            {t("errors.reload")}
          </button>
          {/* Plain anchor: the root boundary sits outside the router. */}
          <a
            href="/"
            className="inline-flex items-center justify-center px-4 py-2 rounded-lg border border-slate-300 text-slate-700 text-sm font-semibold hover:bg-slate-50"
          >
            {t("errors.goHome")}
          </a>
        </div>
      </div>
    </div>
  );
}

/**
 * Catches render errors, reports them via `reportError()` and shows a
 * localized fallback with a reload button. Use `key` to reset it (e.g. per
 * route).
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, hasError: false };

  static getDerivedStateFromError(error: unknown): State {
    return { error, hasError: true };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    reportError(error, {
      source: this.props.variant === "root" ? "root-boundary" : "route-boundary",
      componentStack: info.componentStack,
    });
  }

  render() {
    if (this.state.hasError) {
      return <ErrorFallback error={this.state.error} variant={this.props.variant ?? "route"} />;
    }
    return this.props.children;
  }
}
