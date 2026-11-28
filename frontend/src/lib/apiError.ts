/**
 * Helpers for the backend error contract: `{ "detail": string, "request_id"?: string }`.
 */
import axios from "axios";

interface ErrorBody {
  detail?: unknown;
  request_id?: unknown;
}

function getBody(err: unknown): ErrorBody | undefined {
  if (axios.isAxiosError(err)) {
    const data = err.response?.data;
    if (data && typeof data === "object") return data as ErrorBody;
  }
  return undefined;
}

export function getHttpStatus(err: unknown): number | undefined {
  return axios.isAxiosError(err) ? err.response?.status : undefined;
}

/**
 * Human-readable `detail` from an API error. FastAPI validation errors
 * (an array of `{msg}`) are joined. Returns undefined when nothing usable.
 */
export function getApiErrorDetail(err: unknown): string | undefined {
  const detail = getBody(err)?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : ""))
      .filter(Boolean);
    if (msgs.length) return msgs.join(", ");
  }
  return undefined;
}

/** `detail` when present, otherwise the provided (localized) fallback. */
export function getApiErrorMessage(err: unknown, fallback: string): string {
  return getApiErrorDetail(err) ?? fallback;
}

/** `request_id` from the body or the `X-Request-ID` response header. */
export function getRequestId(err: unknown): string | undefined {
  const fromBody = getBody(err)?.request_id;
  if (typeof fromBody === "string" && fromBody) return fromBody;
  if (axios.isAxiosError(err)) {
    const header = err.response?.headers?.["x-request-id"];
    if (typeof header === "string" && header) return header;
  }
  if (err && typeof err === "object" && "requestId" in err) {
    const rid = (err as { requestId?: unknown }).requestId;
    if (typeof rid === "string" && rid) return rid;
  }
  return undefined;
}

/**
 * Seconds from a `Retry-After` header (delta-seconds or HTTP-date).
 * Returns null when absent or unparsable.
 */
export function parseRetryAfter(
  value: string | null | undefined,
  now: number = Date.now(),
): number | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) return Math.max(0, parseInt(trimmed, 10));
  const date = Date.parse(trimmed);
  if (Number.isNaN(date)) return null;
  return Math.max(0, Math.ceil((date - now) / 1000));
}

export function getRetryAfterSeconds(err: unknown): number | null {
  if (!axios.isAxiosError(err)) return null;
  const header = err.response?.headers?.["retry-after"];
  return parseRetryAfter(typeof header === "string" ? header : header != null ? String(header) : null);
}
