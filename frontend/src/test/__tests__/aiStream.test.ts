import { describe, it, expect, vi } from "vitest";
import { askAIStream, AskStreamError, isAbortError, type AskStreamDeps } from "../../services/aiStream";
import type { AskAIResponse } from "../../types";

const REQUEST = { question: "מה המועד להגשת ערעור?", case_id: 1 };

function sseResponse(chunks: string[], status = 200): Response {
  const enc = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) controller.enqueue(enc.encode(c));
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream" } });
}

function jsonResponse(status: number, data: unknown): Response {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

const FALLBACK: AskAIResponse = { answer: "fallback answer", citations: [] };

function deps(fetchImpl: AskStreamDeps["fetch"], overrides: Partial<AskStreamDeps> = {}): Partial<AskStreamDeps> {
  return {
    fetch: fetchImpl,
    getToken: () => "tok",
    refresh: vi.fn(async () => "tok2"),
    fallback: vi.fn(async () => FALLBACK),
    onSessionExpired: vi.fn(),
    onMfaSetupRequired: vi.fn(),
    ...overrides,
  };
}

describe("askAIStream", () => {
  it("streams deltas and resolves with the done payload", async () => {
    const fetchImpl = vi.fn(async () =>
      sseResponse([
        'event: meta\ndata: {"request_id":"r-1","sources":[{"document_id":4,"page":2}]}\n\n',
        'event: delta\ndata: {"text":"תשו',
        'בה"}\n\nevent: delta\ndata: {"text":" חלקית"}\n\n',
        'event: done\ndata: {"answer":"תשובה מלאה","citations":[{"document_id":4,"page":2,"quote":"ציטוט","verified":true}],"legal_citations":[{"text":"סעיף 5 לחוק החוזים","kind":"statute","verified":false}],"ai_generated":true}\n\n',
      ]),
    );
    const deltas: string[] = [];
    const onMeta = vi.fn();
    const d = deps(fetchImpl);

    const res = await askAIStream(REQUEST, { onDelta: (t) => deltas.push(t), onMeta }, d);

    expect(deltas).toEqual(["תשובה", " חלקית"]);
    expect(onMeta).toHaveBeenCalledWith({ request_id: "r-1", sources: [{ document_id: 4, page: 2 }] });
    expect(res).toEqual({
      answer: "תשובה מלאה",
      citations: [{ document_id: 4, page: 2, quote: "ציטוט", verified: true }],
      legal_citations: [{ text: "סעיף 5 לחוק החוזים", kind: "statute", verified: false }],
      ai_generated: true,
      request_id: "r-1",
    });
    expect(d.fallback).not.toHaveBeenCalled();
    const init = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(init[0]).toMatch(/\/v1\/ai\/ask\/stream$/);
    expect((init[1].headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("refreshes once on 401 and retries with the new token", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(401, { detail: "expired" }))
      .mockResolvedValueOnce(sseResponse(['event: done\ndata: {"answer":"ok","citations":[]}\n\n']));
    const d = deps(fetchImpl);
    const res = await askAIStream(REQUEST, {}, d);
    expect(res.answer).toBe("ok");
    expect(d.refresh).toHaveBeenCalledTimes(1);
    expect((fetchImpl.mock.calls[1][1].headers as Record<string, string>).Authorization).toBe("Bearer tok2");
  });

  it("falls back to POST /v1/ai/ask on non-2xx and on network errors", async () => {
    const d404 = deps(vi.fn(async () => jsonResponse(404, { detail: "Not Found" })));
    expect(await askAIStream(REQUEST, {}, d404)).toMatchObject({ answer: "fallback answer" });
    expect(d404.fallback).toHaveBeenCalledTimes(1);

    const dNet = deps(vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }));
    const onFallback = vi.fn();
    expect(await askAIStream(REQUEST, { onFallback }, dNet)).toMatchObject({ answer: "fallback answer" });
    expect(onFallback).toHaveBeenCalledTimes(1);
  });

  it("falls back when the stream ends without a done event", async () => {
    const d = deps(vi.fn(async () => sseResponse(['event: delta\ndata: {"text":"half"}\n\n'])));
    expect(await askAIStream(REQUEST, {}, d)).toMatchObject({ answer: "fallback answer" });
  });

  it("surfaces an error event without falling back", async () => {
    const d = deps(vi.fn(async () => sseResponse(['event: error\ndata: {"detail":"quota exceeded"}\n\n'])));
    await expect(askAIStream(REQUEST, {}, d)).rejects.toMatchObject({ name: "AskStreamError", message: "quota exceeded" });
    expect(d.fallback).not.toHaveBeenCalled();
  });

  it("routes 403 MFA_SETUP_REQUIRED to the MFA handler", async () => {
    const d = deps(vi.fn(async () => jsonResponse(403, { detail: "MFA_SETUP_REQUIRED" })));
    await expect(askAIStream(REQUEST, {}, d)).rejects.toBeInstanceOf(AskStreamError);
    expect(d.onMfaSetupRequired).toHaveBeenCalledTimes(1);
    expect(d.fallback).not.toHaveBeenCalled();
  });

  it("rejects with an AbortError (no fallback) when stopped", async () => {
    const controller = new AbortController();
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      controller.abort();
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return sseResponse([]);
    });
    const d = deps(fetchImpl as unknown as AskStreamDeps["fetch"]);
    const err = await askAIStream(REQUEST, { signal: controller.signal }, d).catch((e: unknown) => e);
    expect(isAbortError(err)).toBe(true);
    expect(d.fallback).not.toHaveBeenCalled();
  });
});
