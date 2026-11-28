import { describe, it, expect } from "vitest";
import {
  formatDateIL,
  formatTimeIL,
  israelLocalToUtcIso,
  toDate,
  utcToIsraelParts,
} from "../../lib/datetime";

describe("israelLocalToUtcIso", () => {
  it("converts a 00:30 winter deadline (UTC+2) to the previous UTC day", () => {
    expect(israelLocalToUtcIso("2026-01-15", "00:30")).toBe("2026-01-14T22:30:00.000Z");
  });

  it("converts a 00:30 summer deadline (UTC+3) to the previous UTC day", () => {
    expect(israelLocalToUtcIso("2026-07-15", "00:30")).toBe("2026-07-14T21:30:00.000Z");
  });

  it("round-trips a 00:30 Israel-time deadline through ISO and back", () => {
    for (const date of ["2026-01-15", "2026-03-27", "2026-07-15", "2026-10-25", "2026-12-31"]) {
      const iso = israelLocalToUtcIso(date, "00:30");
      expect(utcToIsraelParts(iso)).toEqual({ date, time: "00:30" });
    }
  });

  it("round-trips times around the spring DST switch", () => {
    // Israel moves clocks 02:00 → 03:00 on Friday 2026-03-27.
    const before = israelLocalToUtcIso("2026-03-27", "01:30");
    const after = israelLocalToUtcIso("2026-03-27", "03:30");
    expect(before).toBe("2026-03-26T23:30:00.000Z");
    expect(after).toBe("2026-03-27T00:30:00.000Z");
    expect(utcToIsraelParts(after)).toEqual({ date: "2026-03-27", time: "03:30" });
  });

  it("rejects malformed input", () => {
    expect(() => israelLocalToUtcIso("15/01/2026", "00:30")).toThrow();
    expect(() => israelLocalToUtcIso("2026-01-15", "7pm")).toThrow();
  });
});

describe("utcToIsraelParts", () => {
  it("splits an offset ISO string into Israel-local date and time", () => {
    // 23:15 UTC on Jan 14 is 01:15 on Jan 15 in Israel.
    expect(utcToIsraelParts("2026-01-14T23:15:00Z")).toEqual({ date: "2026-01-15", time: "01:15" });
    expect(utcToIsraelParts("2026-01-15T01:15:00+02:00")).toEqual({ date: "2026-01-15", time: "01:15" });
  });

  it("returns empty parts for invalid input", () => {
    expect(utcToIsraelParts("not a date")).toEqual({ date: "", time: "" });
    expect(utcToIsraelParts(null)).toEqual({ date: "", time: "" });
  });
});

describe("toDate", () => {
  it("treats naive ISO datetimes as UTC", () => {
    expect(toDate("2026-01-14T22:30:00")?.toISOString()).toBe("2026-01-14T22:30:00.000Z");
  });
});

describe("display formatting", () => {
  it("shows the Israel calendar day, not the UTC day", () => {
    const iso = israelLocalToUtcIso("2026-01-15", "00:30");
    expect(formatDateIL(iso, "en", { year: "numeric", month: "2-digit", day: "2-digit" })).toBe("01/15/2026");
    expect(formatTimeIL(iso, "en")).toBe("00:30");
  });

  it("returns a placeholder for empty values", () => {
    expect(formatDateIL(undefined)).toBe("—");
  });
});
