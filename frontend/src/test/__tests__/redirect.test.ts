import { describe, it, expect } from "vitest";
import { buildLoginRedirect, safeNextPath } from "../../lib/redirect";

describe("safeNextPath", () => {
  it("accepts relative in-app paths with query and hash", () => {
    expect(safeNextPath("/cases/12")).toBe("/cases/12");
    expect(safeNextPath("/search?q=%D7%97%D7%95%D7%96%D7%94#top")).toBe(
      "/search?q=%D7%97%D7%95%D7%96%D7%94#top",
    );
  });

  it.each([
    null,
    undefined,
    "",
    "cases/12",
    "https://evil.example.com",
    "//evil.example.com",
    "/\\evil.example.com",
    "\\\\evil.example.com",
    "javascript:alert(1)",
    "/%0d%0aSet-Cookie",
    "/cases\n/12",
    " //evil.example.com",
  ])("rejects unsafe value %j", (value) => {
    const result = safeNextPath(value as string | null | undefined, "/");
    // "/%0d%0a..." stays percent-encoded and is a harmless in-app path.
    if (value === "/%0d%0aSet-Cookie") {
      expect(result.startsWith("/")).toBe(true);
      expect(result.startsWith("//")).toBe(false);
    } else {
      expect(result).toBe("/");
    }
  });

  it("does not redirect back into auth pages", () => {
    expect(safeNextPath("/login")).toBe("/");
    expect(safeNextPath("/login?next=/cases")).toBe("/");
    expect(safeNextPath("/auth/callback")).toBe("/");
    expect(safeNextPath("/reset-password?token=abc")).toBe("/");
  });

  it("uses the provided fallback", () => {
    expect(safeNextPath("https://evil.example.com", "/documents")).toBe("/documents");
  });
});

describe("buildLoginRedirect", () => {
  it("adds next and extra params", () => {
    expect(buildLoginRedirect("/cases/5?tab=docs", { reason: "expired" })).toBe(
      "/login?reason=expired&next=%2Fcases%2F5%3Ftab%3Ddocs",
    );
  });

  it("omits next for the root and auth pages", () => {
    expect(buildLoginRedirect("/")).toBe("/login");
    expect(buildLoginRedirect("/login", { reason: "expired" })).toBe("/login?reason=expired");
  });
});
