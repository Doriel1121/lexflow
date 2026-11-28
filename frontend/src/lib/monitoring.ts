/**
 * Error reporting hook.
 *
 * Today this only logs to the console. A Sentry (or similar) integration
 * should implement `reportError` — e.g. `Sentry.captureException(error, { extra: context })` —
 * without callers having to change.
 */
import { getRequestId } from "./apiError";

export interface ErrorContext {
  /** Where the error was caught, e.g. "root-boundary", "route-boundary". */
  source?: string;
  /** React component stack from an error boundary. */
  componentStack?: string | null;
  /** Backend request id, when the error came from an API call. */
  requestId?: string;
  [key: string]: unknown;
}

export function reportError(error: unknown, context: ErrorContext = {}): void {
  const requestId = context.requestId ?? getRequestId(error);
  console.error("[LexFlow] reportError", error, { ...context, requestId });
}

let globalHandlersInstalled = false;

/** Forward uncaught errors / unhandled promise rejections to `reportError`. */
export function installGlobalErrorHandlers(): void {
  if (globalHandlersInstalled || typeof window === "undefined") return;
  globalHandlersInstalled = true;
  window.addEventListener("error", (event) => {
    reportError(event.error ?? event.message, { source: "window.onerror" });
  });
  window.addEventListener("unhandledrejection", (event) => {
    reportError(event.reason, { source: "unhandledrejection" });
  });
}
