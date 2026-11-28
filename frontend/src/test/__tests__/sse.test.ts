import { describe, it, expect } from "vitest";
import { SseParser, readSseStream, type SseEvent } from "../../lib/sse";

function feed(chunks: string[]): SseEvent[] {
  const parser = new SseParser();
  return chunks.flatMap((c) => parser.push(c));
}

describe("SseParser", () => {
  it("parses a complete event", () => {
    expect(feed(['event: delta\ndata: {"text":"שלום"}\n\n'])).toEqual([
      { event: "delta", data: '{"text":"שלום"}' },
    ]);
  });

  it("reassembles events split across chunks at arbitrary positions", () => {
    const stream =
      'event: meta\ndata: {"request_id":"r1"}\n\nevent: delta\ndata: {"text":"a"}\n\nevent: done\ndata: {"answer":"a"}\n\n';
    // Every possible single split point, plus one-character chunks.
    for (let i = 1; i < stream.length; i++) {
      const events = feed([stream.slice(0, i), stream.slice(i)]);
      expect(events.map((e) => e.event)).toEqual(["meta", "delta", "done"]);
    }
    const perChar = feed(stream.split(""));
    expect(perChar).toEqual([
      { event: "meta", data: '{"request_id":"r1"}' },
      { event: "delta", data: '{"text":"a"}' },
      { event: "done", data: '{"answer":"a"}' },
    ]);
  });

  it("does not emit an event until the terminating blank line arrives", () => {
    const parser = new SseParser();
    expect(parser.push("event: delta\ndata: x\n")).toEqual([]);
    expect(parser.push("\n")).toEqual([{ event: "delta", data: "x" }]);
  });

  it("joins multi-line data with newlines", () => {
    expect(feed(["data: line one\ndata: line two\ndata:\ndata: line four\n\n"])).toEqual([
      { event: "message", data: "line one\nline two\n\nline four" },
    ]);
  });

  it("ignores comment / keep-alive lines", () => {
    expect(feed([": ping\n\n", ":keep-alive\nevent: delta\n: inline comment\ndata: x\n\n"])).toEqual([
      { event: "delta", data: "x" },
    ]);
  });

  it("handles CRLF and lone CR line endings, including a CRLF split across chunks", () => {
    expect(feed(["event: a\r\ndata: 1\r\n\r\n", "event: b\rdata: 2\r\r"])).toEqual([
      { event: "a", data: "1" },
      { event: "b", data: "2" },
    ]);
    // "\r" at the end of one chunk and "\n" at the start of the next is ONE line break.
    expect(feed(["data: x\r", "\n\r", "\n"])).toEqual([{ event: "message", data: "x" }]);
  });

  it("strips only a single leading space after the colon and accepts fields without a value", () => {
    expect(feed(["data:  two spaces\n\n", "data\n\n"])).toEqual([
      { event: "message", data: " two spaces" },
      { event: "message", data: "" },
    ]);
  });

  it("does not dispatch events without data and resets the event type", () => {
    expect(feed(["event: orphan\n\n", "data: y\n\n"])).toEqual([{ event: "message", data: "y" }]);
  });

  it("records id and retry fields and ignores unknown fields", () => {
    expect(feed(["id: 7\nretry: 1500\nfoo: bar\ndata: z\n\n"])).toEqual([
      { event: "message", data: "z", id: "7", retry: 1500 },
    ]);
  });

  it("drops an incomplete trailing event on flush unless asked to dispatch it", () => {
    const a = new SseParser();
    a.push("data: partial");
    expect(a.flush()).toEqual([]);
    const b = new SseParser();
    b.push("data: partial");
    expect(b.flush(true)).toEqual([{ event: "message", data: "partial" }]);
  });
});

describe("readSseStream", () => {
  function streamOf(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
    return new ReadableStream<Uint8Array>({
      start(controller) {
        for (const c of chunks) controller.enqueue(c);
        controller.close();
      },
    });
  }

  it("decodes UTF-8 characters split across network chunks", async () => {
    const bytes = new TextEncoder().encode('event: delta\ndata: {"text":"עורך דין"}\n\n');
    // Split inside a multi-byte Hebrew character.
    const hebrewStart = bytes.indexOf(0xd7);
    const chunks = [bytes.slice(0, hebrewStart + 1), bytes.slice(hebrewStart + 1, hebrewStart + 5), bytes.slice(hebrewStart + 5)];
    const events: SseEvent[] = [];
    await readSseStream(streamOf(chunks), (e) => {
      events.push(e);
    });
    expect(events).toEqual([{ event: "delta", data: '{"text":"עורך דין"}' }]);
  });

  it("stops reading when the handler returns 'stop'", async () => {
    const enc = new TextEncoder();
    const events: string[] = [];
    await readSseStream(streamOf([enc.encode("event: done\ndata: 1\n\nevent: delta\ndata: 2\n\n")]), (e) => {
      events.push(e.event);
      return e.event === "done" ? "stop" : undefined;
    });
    expect(events).toEqual(["done"]);
  });
});
