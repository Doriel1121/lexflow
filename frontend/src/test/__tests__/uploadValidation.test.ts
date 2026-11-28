import { describe, it, expect } from "vitest";
import { MAX_UPLOAD_BYTES, validateUploadFile } from "../../services/documents";
import { parseRetryAfter } from "../../lib/apiError";

const fakeFile = (name: string, size: number) => ({ name, size }) as File;

describe("validateUploadFile (mirrors backend upload contract)", () => {
  it.each(["a.pdf", "b.DOCX", "c.txt", "d.jpg", "e.jpeg", "f.png", "g.tif", "h.TIFF"])("accepts %s", (name) => {
    expect(validateUploadFile(fakeFile(name, 1024))).toBeNull();
  });

  it.each(["legacy.doc", "mail.eml", "mail.msg", "script.exe", "noext"])("rejects type of %s", (name) => {
    expect(validateUploadFile(fakeFile(name, 1024))).toBe("type");
  });

  it("rejects empty and oversize files", () => {
    expect(validateUploadFile(fakeFile("a.pdf", 0))).toBe("empty");
    expect(validateUploadFile(fakeFile("a.pdf", MAX_UPLOAD_BYTES + 1))).toBe("size");
    expect(validateUploadFile(fakeFile("a.pdf", MAX_UPLOAD_BYTES))).toBeNull();
  });
});

describe("parseRetryAfter", () => {
  it("parses delta-seconds and HTTP dates", () => {
    expect(parseRetryAfter("42")).toBe(42);
    const now = Date.parse("2026-11-27T10:00:00Z");
    expect(parseRetryAfter("Fri, 27 Nov 2026 10:00:30 GMT", now)).toBe(30);
    expect(parseRetryAfter(null)).toBeNull();
    expect(parseRetryAfter("soon")).toBeNull();
  });
});
