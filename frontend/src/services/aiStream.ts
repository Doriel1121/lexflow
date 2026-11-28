/**
 * Ask AI over Server-Sent Events: `POST /v1/ai/ask/stream`.
 *
 * EventSource can't POST or send a Bearer header, so this uses `fetch` +
 * `ReadableStream`. Events: `meta` {request_id, sources}, repeated `delta`
 * {text}, final `done` {answer, citations, legal_citations, ai_generated},
 * or `error` {detail}.
 *
 * - 401 → the shared single-flight refresh runs once, then one retry.
 * - 403 MFA_SETUP_REQUIRED → the global MFA redirect.
 * - Network error, non-2xx (except the above / 429), a non-SSE response, or
 *   a stream that ends without `done` → falls back to `POST /v1/ai/ask`.
 * - Abort (Stop button) rejects with an AbortError and never falls back.
 */
import { API_BASE_URL } from "../lib/config";
import { getAccessToken } from "../lib/authToken";
import { readSseStream } from "../lib/sse";
import { isMfaSetupRequiredResponse } from "../lib/mfa";
import { parseRetryAfter } from "../lib/apiError";
import { handleMfaSetupRequired, handleSessionExpired, isRefreshRejected, refreshAccessToken } from "./api";
import aiService from "./ai";
import type { AskAIRequest, AskAIResponse, Citation, LegalCitation } from "../types";

export interface AskStreamMeta {
  request_id?: string;
  sources?: Array<{ document_id: number; page?: number | null }>;
}

export interface AskStreamCallbacks {
  signal?: AbortSignal;
  onMeta?: (meta: AskStreamMeta) => void;
  onDelta?: (text: string) => void;
  /** The stream couldn't be used; the non-streaming endpoint is being called. */
  onFallback?: () => void;
}

/** A definitive failure that must be shown to the user (no fallback). */
export class AskStreamError extends Error {
  constructor(
    message: string,
    readonly status?: number,
    readonly retryAfter?: number | null,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "AskStreamError";
  }
}

export interface AskStreamDeps {
  fetch: typeof fetch;
  getToken: () => string | null;
  refresh: () => Promise<string>;
  fallback: (request: AskAIRequest, signal?: AbortSignal) => Promise<AskAIResponse>;
  onSessionExpired: () => void;
  onMfaSetupRequired: () => void;
}

const defaultDeps: AskStreamDeps = {
  fetch: (...args) => fetch(...args),
  getToken: getAccessToken,
  refresh: refreshAccessToken,
  fallback: (request, signal) => aiService.askAI(request, { signal }),
  onSessionExpired: handleSessionExpired,
  onMfaSetupRequired: handleMfaSetupRequired,
};

export function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== "object") return false;
  const name = (err as { name?: unknown }).name;
  return name === "AbortError" || name === "CanceledError";
}

function abortError(): Error {
  try {
    return new DOMException("The request was aborted", "AbortError");
  } catch {
    const err = new Error("The request was aborted");
    err.name = "AbortError";
    return err;
  }
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

async function readJsonBody(response: Response): Promise<unknown> {
  try {
    return safeJson(await response.text());
  } catch {
    return undefined;
  }
}

function detailOf(body: unknown): string | undefined {
  if (body && typeof body === "object") {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail) return detail;
  }
  return undefined;
}

function normalizeCitations(value: unknown): Citation[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((c): c is Record<string, unknown> => !!c && typeof c === "object" && typeof (c as { document_id?: unknown }).document_id === "number")
    .map((c) => ({
      document_id: c.document_id as number,
      page: typeof c.page === "number" ? c.page : null,
      quote: typeof c.quote === "string" ? c.quote : null,
      verified: c.verified === true,
    }));
}

function normalizeLegalCitations(value: unknown): LegalCitation[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((c): c is Record<string, unknown> => !!c && typeof c === "object" && typeof (c as { text?: unknown }).text === "string")
    .map((c) => ({
      text: c.text as string,
      kind: c.kind === "case" ? "case" : "statute",
      verified: c.verified === true,
    }));
}

/** Normalizes a `done` event (or a non-streaming response) into an AskAIResponse. */
export function normalizeAskResponse(payload: unknown, fallbackAnswer = "", requestId?: string): AskAIResponse {
  const p = (payload && typeof payload === "object" ? payload : {}) as Record<string, unknown>;
  return {
    answer: typeof p.answer === "string" ? p.answer : fallbackAnswer,
    citations: normalizeCitations(p.citations),
    legal_citations: normalizeLegalCitations(p.legal_citations),
    ai_generated: p.ai_generated !== false,
    request_id: typeof p.request_id === "string" ? p.request_id : requestId,
  };
}

function isEventStream(response: Response): boolean {
  return (response.headers.get("content-type") ?? "").toLowerCase().includes("text/event-stream");
}

export async function askAIStream(
  request: AskAIRequest,
  callbacks: AskStreamCallbacks = {},
  deps: Partial<AskStreamDeps> = {},
): Promise<AskAIResponse> {
  const d: AskStreamDeps = { ...defaultDeps, ...deps };
  const { signal } = callbacks;

  const fallback = async (): Promise<AskAIResponse> => {
    if (signal?.aborted) throw abortError();
    callbacks.onFallback?.();
    return normalizeAskResponse(await d.fallback(request, signal));
  };

  const send = (token: string | null) =>
    d.fetch(`${API_BASE_URL}/v1/ai/ask/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(request),
      signal,
      credentials: "include",
    });

  let response: Response;
  try {
    response = await send(d.getToken());
    if (response.status === 401) {
      let token: string;
      try {
        token = await d.refresh();
      } catch (refreshError) {
        if (isRefreshRejected(refreshError)) {
          d.onSessionExpired();
          throw new AskStreamError("Session expired", 401);
        }
        throw refreshError; // network → fallback below
      }
      response = await send(token);
      if (response.status === 401) throw new AskStreamError("Not authenticated", 401);
    }
  } catch (err) {
    if (isAbortError(err) || signal?.aborted) throw abortError();
    if (err instanceof AskStreamError) throw err;
    return fallback(); // network error
  }

  if (response.status === 403 || response.status === 429) {
    const body = await readJsonBody(response);
    if (response.status === 403 && isMfaSetupRequiredResponse(403, body)) {
      d.onMfaSetupRequired();
      throw new AskStreamError(detailOf(body) ?? "MFA_SETUP_REQUIRED", 403);
    }
    if (response.status === 429) {
      throw new AskStreamError(
        detailOf(body) ?? "Too many requests",
        429,
        parseRetryAfter(response.headers.get("retry-after")),
      );
    }
    return fallback();
  }

  if (!response.ok || !response.body || !isEventStream(response)) {
    return fallback();
  }

  let requestId: string | undefined;
  let answerSoFar = "";
  // Assigned inside the event callback (a holder keeps TS narrowing honest).
  const outcome: { result: AskAIResponse | null; error: string | null } = { result: null, error: null };

  try {
    await readSseStream(response.body, (event) => {
      const payload = safeJson(event.data);
      switch (event.event) {
        case "meta": {
          const meta = (payload ?? {}) as AskStreamMeta;
          requestId = typeof meta.request_id === "string" ? meta.request_id : undefined;
          callbacks.onMeta?.(meta);
          return undefined;
        }
        case "delta": {
          const text = (payload as { text?: unknown } | undefined)?.text;
          if (typeof text === "string" && text) {
            answerSoFar += text;
            callbacks.onDelta?.(text);
          }
          return undefined;
        }
        case "done":
          outcome.result = normalizeAskResponse(payload, answerSoFar, requestId);
          return "stop";
        case "error":
          outcome.error = detailOf(payload) ?? "AI error";
          return "stop";
        default:
          return undefined; // unknown events are ignored
      }
    });
  } catch (err) {
    if (isAbortError(err) || signal?.aborted) throw abortError();
    return fallback(); // connection dropped mid-stream
  }

  if (outcome.error !== null) throw new AskStreamError(outcome.error, undefined, undefined, requestId);
  if (outcome.result) return outcome.result;
  if (signal?.aborted) throw abortError();
  return fallback(); // stream ended without `done`
}
