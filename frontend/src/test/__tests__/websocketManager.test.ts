import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  WebSocketManager,
  WebSocketAuthError,
  computeReconnectDelay,
  MAX_RECONNECT_DELAY_MS,
  type SocketLike,
} from "../../services/websocketManager";

class FakeSocket implements SocketLike {
  readyState = 0;
  onopen: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  closed = false;
  constructor(public url: string) {}
  close() {
    this.closed = true;
    this.readyState = 3;
  }
  open() {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }
  serverClose(code: number) {
    this.readyState = 3;
    this.onclose?.({ code } as CloseEvent);
  }
  send(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) } as MessageEvent);
  }
}

const flush = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
};

function setup(fetchTicket?: () => Promise<string>) {
  const sockets: FakeSocket[] = [];
  let ticketN = 0;
  const fetchTicketMock = vi.fn(fetchTicket ?? (async () => `t${++ticketN}`));
  const manager = new WebSocketManager({
    fetchTicket: fetchTicketMock,
    createSocket: (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s;
    },
    buildUrl: (ticket) => `wss://api.example.com/v1/ws/notifications/${ticket}`,
    random: () => 0.5, // no jitter
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (h) => clearTimeout(h),
  });
  return { manager, sockets, fetchTicketMock };
}

describe("computeReconnectDelay", () => {
  it("grows exponentially from 1s and caps at 30s", () => {
    const noJitter = () => 0.5;
    expect(computeReconnectDelay(0, noJitter)).toBe(1000);
    expect(computeReconnectDelay(1, noJitter)).toBe(2000);
    expect(computeReconnectDelay(4, noJitter)).toBe(16000);
    expect(computeReconnectDelay(5, noJitter)).toBe(30000);
    expect(computeReconnectDelay(50, noJitter)).toBe(30000);
  });

  it("applies bounded jitter and never exceeds the cap", () => {
    expect(computeReconnectDelay(0, () => 0)).toBe(800);
    expect(computeReconnectDelay(0, () => 1)).toBe(1200);
    expect(computeReconnectDelay(10, () => 1)).toBe(MAX_RECONNECT_DELAY_MS);
  });
});

describe("WebSocketManager", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("uses a fresh ticket in the URL for every (re)connect and never the token", async () => {
    const { manager, sockets, fetchTicketMock } = setup();
    manager.connect();
    await flush();
    expect(sockets[0].url).toBe("wss://api.example.com/v1/ws/notifications/t1");
    sockets[0].open();
    sockets[0].serverClose(1006);
    await vi.advanceTimersByTimeAsync(1000);
    await flush();
    expect(fetchTicketMock).toHaveBeenCalledTimes(2);
    expect(sockets[1].url).toBe("wss://api.example.com/v1/ws/notifications/t2");
  });

  it("backs off exponentially and resets after a successful open", async () => {
    const { manager, sockets } = setup();
    manager.connect();
    await flush();
    sockets[0].serverClose(1006);
    await vi.advanceTimersByTimeAsync(999);
    expect(sockets).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await flush();
    expect(sockets).toHaveLength(2);

    sockets[1].serverClose(1006); // second failure → 2s
    await vi.advanceTimersByTimeAsync(1999);
    expect(sockets).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    await flush();
    expect(sockets).toHaveLength(3);

    sockets[2].open(); // success resets the attempt counter
    sockets[2].serverClose(1006);
    await vi.advanceTimersByTimeAsync(1000);
    await flush();
    expect(sockets).toHaveLength(4);
  });

  it.each([4401, 4403])("stops reconnecting on auth close code %i", async (code) => {
    const { manager, sockets } = setup();
    manager.connect();
    await flush();
    sockets[0].open();
    sockets[0].serverClose(code);
    await vi.advanceTimersByTimeAsync(60000);
    await flush();
    expect(sockets).toHaveLength(1);
    expect(manager.hasAuthFailed()).toBe(true);
  });

  it("stops when the ticket request is rejected with 401", async () => {
    const { manager, sockets, fetchTicketMock } = setup(async () => {
      throw new WebSocketAuthError();
    });
    manager.connect();
    await flush();
    await vi.advanceTimersByTimeAsync(60000);
    expect(fetchTicketMock).toHaveBeenCalledTimes(1);
    expect(sockets).toHaveLength(0);
    expect(manager.hasAuthFailed()).toBe(true);
  });

  it("retries with backoff when the ticket request fails for other reasons", async () => {
    let calls = 0;
    const { manager, sockets } = setup(async () => {
      calls += 1;
      if (calls === 1) throw new Error("network");
      return "ok";
    });
    manager.connect();
    await flush();
    expect(sockets).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1000);
    await flush();
    expect(sockets).toHaveLength(1);
  });

  it("disconnect() closes the socket and never reconnects", async () => {
    const { manager, sockets } = setup();
    manager.connect();
    await flush();
    sockets[0].open();
    manager.disconnect();
    expect(sockets[0].closed).toBe(true);
    await vi.advanceTimersByTimeAsync(60000);
    await flush();
    expect(sockets).toHaveLength(1);
    expect(manager.isConnected()).toBe(false);
  });

  it("disconnect() during an in-flight ticket request aborts the connect", async () => {
    let resolveTicket: (t: string) => void = () => {};
    const { manager, sockets } = setup(
      () => new Promise<string>((resolve) => (resolveTicket = resolve)),
    );
    manager.connect();
    manager.disconnect();
    resolveTicket("late");
    await flush();
    expect(sockets).toHaveLength(0);
  });

  it("delivers messages to listeners and drops heartbeats", async () => {
    const { manager, sockets } = setup();
    const listener = vi.fn();
    manager.onMessage(listener);
    manager.connect();
    await flush();
    sockets[0].open();
    sockets[0].send({ type: "heartbeat" });
    sockets[0].send({ type: "DOCUMENT_PROCESSED", document_id: 7 });
    expect(listener).toHaveBeenCalledTimes(1);
    expect(listener).toHaveBeenCalledWith({ type: "DOCUMENT_PROCESSED", document_id: 7 });
  });
});
