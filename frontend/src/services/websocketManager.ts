/**
 * Global WebSocket manager — one persistent connection for the whole app.
 *
 * Auth: a short-lived ticket is fetched from `POST /v1/ws/ticket` before
 * EVERY (re)connect; the access token never appears in the URL.
 * Reconnect: exponential backoff with jitter (1s → 30s cap), reset after a
 * successful open. Stops for good on auth failures (ticket 401/403 or close
 * codes 4401/4403) — the axios refresh flow owns the session from there.
 * `disconnect()` never triggers a reconnect.
 */
import { getWsBaseUrl } from "../lib/config";
import api from "./api";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type WebSocketMessage = { type?: string; [key: string]: any };
type MessageListener = (data: WebSocketMessage) => void;
type ConnectionListener = (connected: boolean) => void;

export const INITIAL_RECONNECT_DELAY_MS = 1000;
export const MAX_RECONNECT_DELAY_MS = 30000;
export const AUTH_CLOSE_CODES = new Set([4401, 4403]);

/** Raised by `fetchTicket` when the ticket request was rejected for auth reasons. */
export class WebSocketAuthError extends Error {
  constructor(message = "WebSocket ticket rejected") {
    super(message);
    this.name = "WebSocketAuthError";
  }
}

/**
 * Backoff delay for the given (0-based) attempt: 1s, 2s, 4s, … capped at 30s,
 * with ±20% jitter (never above the cap).
 */
export function computeReconnectDelay(
  attempt: number,
  random: () => number = Math.random,
): number {
  const base = Math.min(
    MAX_RECONNECT_DELAY_MS,
    INITIAL_RECONNECT_DELAY_MS * 2 ** Math.max(0, attempt),
  );
  const jittered = base * (0.8 + 0.4 * random());
  return Math.round(Math.min(MAX_RECONNECT_DELAY_MS, jittered));
}

export interface SocketLike {
  readyState: number;
  onopen: ((ev: Event) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  close(code?: number, reason?: string): void;
}

export interface WebSocketManagerDeps {
  fetchTicket: () => Promise<string>;
  createSocket: (url: string) => SocketLike;
  buildUrl: (ticket: string) => string;
  random: () => number;
  setTimeout: (fn: () => void, ms: number) => ReturnType<typeof setTimeout>;
  clearTimeout: (handle: ReturnType<typeof setTimeout>) => void;
}

const OPEN = 1;
const CONNECTING = 0;

export class WebSocketManager {
  private ws: SocketLike | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private attempt = 0;
  private connecting = false;
  /** True between connect() and disconnect()/auth failure. */
  private shouldRun = false;
  /** Incremented on every disconnect so in-flight work can detect staleness. */
  private generation = 0;
  private authFailed = false;
  private messageListeners = new Set<MessageListener>();
  private connectionStateListeners = new Set<ConnectionListener>();

  constructor(private readonly deps: WebSocketManagerDeps) {}

  /** Start (or keep) the connection. Safe to call repeatedly. */
  connect(): void {
    this.shouldRun = true;
    this.authFailed = false;
    if (this.reconnectTimer) {
      this.deps.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    void this.open();
  }

  /** Close the connection and cancel any pending reconnect. */
  disconnect(): void {
    this.shouldRun = false;
    this.generation += 1;
    this.connecting = false;
    this.attempt = 0;
    if (this.reconnectTimer) {
      this.deps.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      ws.onerror = null;
      ws.onmessage = null;
      ws.onopen = null;
      try {
        ws.close(1000, "client disconnect");
      } catch {
        /* ignore */
      }
      this.notifyConnectionState(false);
    }
  }

  isConnected(): boolean {
    return this.ws?.readyState === OPEN;
  }

  /** True when reconnecting stopped because of an auth failure. */
  hasAuthFailed(): boolean {
    return this.authFailed;
  }

  onMessage(listener: MessageListener): () => void {
    this.messageListeners.add(listener);
    return () => {
      this.messageListeners.delete(listener);
    };
  }

  onConnectionStateChange(listener: ConnectionListener): () => void {
    this.connectionStateListeners.add(listener);
    listener(this.isConnected());
    return () => {
      this.connectionStateListeners.delete(listener);
    };
  }

  // ── internals ────────────────────────────────────────────────────────────

  private async open(): Promise<void> {
    if (!this.shouldRun || this.connecting) return;
    if (this.ws && (this.ws.readyState === OPEN || this.ws.readyState === CONNECTING)) {
      return;
    }

    this.connecting = true;
    const generation = this.generation;

    let ticket: string;
    try {
      ticket = await this.deps.fetchTicket();
    } catch (err) {
      if (generation !== this.generation) return;
      this.connecting = false;
      if (err instanceof WebSocketAuthError) {
        this.stopForAuth();
      } else {
        this.scheduleReconnect();
      }
      return;
    }

    if (generation !== this.generation || !this.shouldRun) return;

    let ws: SocketLike;
    try {
      ws = this.deps.createSocket(this.deps.buildUrl(ticket));
    } catch {
      this.connecting = false;
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;

    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.connecting = false;
      this.attempt = 0;
      this.notifyConnectionState(true);
      window.dispatchEvent(new CustomEvent("websocket_connected"));
    };

    ws.onmessage = (event: MessageEvent) => {
      if (this.ws !== ws) return;
      this.handleMessage(event.data);
    };

    ws.onerror = () => {
      // onclose always follows; reconnect is handled there.
    };

    ws.onclose = (event: CloseEvent) => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.connecting = false;
      this.notifyConnectionState(false);
      if (!this.shouldRun) return;
      if (AUTH_CLOSE_CODES.has(event.code)) {
        this.stopForAuth();
        return;
      }
      this.scheduleReconnect();
    };
  }

  private handleMessage(raw: unknown): void {
    let data: WebSocketMessage;
    try {
      data = typeof raw === "string" ? JSON.parse(raw) : (raw as WebSocketMessage);
    } catch {
      return;
    }
    if (!data || typeof data !== "object") return;
    if (data.type === "heartbeat" || data.type === "pong") return;

    // DOM events kept for components that listen on window.
    if (data.type === "DOCUMENT_PROCESSED") {
      window.dispatchEvent(
        new CustomEvent("document_processed", { detail: data }),
      );
    } else if (data.type === "DOCUMENT_STATUS_UPDATE") {
      window.dispatchEvent(
        new CustomEvent("document_status_update", { detail: data }),
      );
    }

    this.messageListeners.forEach((listener) => {
      try {
        listener(data);
      } catch (err) {
        console.error("[WebSocket] listener error", err);
      }
    });
  }

  private scheduleReconnect(): void {
    if (!this.shouldRun || this.reconnectTimer) return;
    const delay = computeReconnectDelay(this.attempt, this.deps.random);
    this.attempt += 1;
    this.reconnectTimer = this.deps.setTimeout(() => {
      this.reconnectTimer = null;
      void this.open();
    }, delay);
  }

  private stopForAuth(): void {
    this.shouldRun = false;
    this.authFailed = true;
    if (this.reconnectTimer) {
      this.deps.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private notifyConnectionState(connected: boolean): void {
    this.connectionStateListeners.forEach((listener) => {
      try {
        listener(connected);
      } catch (err) {
        console.error("[WebSocket] connection listener error", err);
      }
    });
  }
}

// ── Singleton wired to the real API ─────────────────────────────────────────

async function fetchTicketFromApi(): Promise<string> {
  try {
    const res = await api.post<{ ticket: string; expires_in: number }>("/v1/ws/ticket");
    if (!res.data?.ticket) throw new Error("Empty WebSocket ticket");
    return res.data.ticket;
  } catch (err) {
    const status = (err as { response?: { status?: number } })?.response?.status;
    if (status === 401 || status === 403) throw new WebSocketAuthError();
    throw err;
  }
}

const websocketManager = new WebSocketManager({
  fetchTicket: fetchTicketFromApi,
  createSocket: (url) => new WebSocket(url),
  buildUrl: (ticket) =>
    `${getWsBaseUrl()}/v1/ws/notifications/${encodeURIComponent(ticket)}`,
  random: Math.random,
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (handle) => clearTimeout(handle),
});

export default websocketManager;
