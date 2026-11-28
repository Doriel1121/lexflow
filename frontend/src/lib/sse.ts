/**
 * Incremental Server-Sent Events parser (WHATWG "event stream" rules).
 *
 * Feed it decoded text in arbitrary chunks — an event, a line, or even a
 * CRLF pair may be split across chunks — and it returns every complete
 * event. Handles `\n`, `\r\n` and `\r` line endings, multi-line `data:`
 * (joined with "\n"), comment lines (`:` prefix, ignored), the optional
 * single space after the colon, and fields without a value.
 */

export interface SseEvent {
  /** `event:` field; "message" when absent. */
  event: string;
  data: string;
  id?: string;
  retry?: number;
}

export class SseParser {
  private buffer = "";
  private dataLines: string[] = [];
  private eventType = "";
  private lastEventId: string | undefined;
  private retry: number | undefined;
  /** A chunk ended with "\r": a "\n" at the start of the next chunk belongs to it. */
  private pendingCR = false;

  /** Parse a chunk; returns the events completed by it (possibly none). */
  push(chunk: string): SseEvent[] {
    if (!chunk) return [];
    let text = chunk;
    if (this.pendingCR) {
      this.pendingCR = false;
      if (text.startsWith("\n")) text = text.slice(1);
    }
    this.buffer += text;

    const events: SseEvent[] = [];
    let start = 0;
    for (let i = 0; i < this.buffer.length; i++) {
      const ch = this.buffer[i];
      if (ch !== "\n" && ch !== "\r") continue;
      const line = this.buffer.slice(start, i);
      if (ch === "\r") {
        if (i + 1 < this.buffer.length) {
          if (this.buffer[i + 1] === "\n") i++;
        } else {
          this.pendingCR = true;
        }
      }
      start = i + 1;
      const event = this.processLine(line);
      if (event) events.push(event);
    }
    this.buffer = this.buffer.slice(start);
    return events;
  }

  /**
   * End of stream. Per spec an incomplete trailing event (no blank line) is
   * discarded; this returns it anyway when `dispatchIncomplete` is true.
   */
  flush(dispatchIncomplete = false): SseEvent[] {
    const events: SseEvent[] = [];
    if (this.buffer) {
      const event = this.processLine(this.buffer);
      this.buffer = "";
      if (event) events.push(event);
    }
    if (dispatchIncomplete) {
      const event = this.dispatch();
      if (event) events.push(event);
    } else {
      this.resetEvent();
    }
    return events;
  }

  private processLine(line: string): SseEvent | null {
    if (line === "") return this.dispatch();
    if (line.startsWith(":")) return null; // comment / keep-alive

    const colon = line.indexOf(":");
    let field: string;
    let value: string;
    if (colon === -1) {
      field = line;
      value = "";
    } else {
      field = line.slice(0, colon);
      value = line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
    }

    switch (field) {
      case "event":
        this.eventType = value;
        break;
      case "data":
        this.dataLines.push(value);
        break;
      case "id":
        if (!value.includes("\u0000")) this.lastEventId = value;
        break;
      case "retry":
        if (/^\d+$/.test(value)) this.retry = parseInt(value, 10);
        break;
      default:
        break; // unknown field: ignored
    }
    return null;
  }

  private dispatch(): SseEvent | null {
    if (this.dataLines.length === 0) {
      // Per spec: no data → nothing to dispatch (the event type is reset).
      this.eventType = "";
      return null;
    }
    const event: SseEvent = {
      event: this.eventType || "message",
      data: this.dataLines.join("\n"),
    };
    if (this.lastEventId !== undefined) event.id = this.lastEventId;
    if (this.retry !== undefined) event.retry = this.retry;
    this.resetEvent();
    return event;
  }

  private resetEvent(): void {
    this.dataLines = [];
    this.eventType = "";
  }
}

/**
 * Read a `text/event-stream` body and call `onEvent` for each event.
 * UTF-8 is decoded in streaming mode, so a multi-byte character (Hebrew)
 * split across network chunks is decoded correctly.
 */
export async function readSseStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: SseEvent) => void | "stop",
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  const parser = new SseParser();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      const text = done ? decoder.decode() : decoder.decode(value, { stream: true });
      const events = done ? [...parser.push(text), ...parser.flush()] : parser.push(text);
      for (const event of events) {
        if (onEvent(event) === "stop") {
          await reader.cancel().catch(() => undefined);
          return;
        }
      }
      if (done) return;
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      /* already released */
    }
  }
}
