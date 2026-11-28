/**
 * Date/time helpers pinned to Israel time (Asia/Jerusalem), using native Intl
 * only. All display and all user-entered deadline times are interpreted in
 * Israel time regardless of the browser's own timezone.
 */

export const APP_TIME_ZONE = "Asia/Jerusalem";

export type DateInput = string | number | Date | null | undefined;

const NAIVE_DATETIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

/**
 * Parses an API value into a Date. Naive ISO datetimes without an offset
 * (legacy backend timestamps) are treated as UTC.
 */
export function toDate(value: DateInput): Date | null {
  if (value === null || value === undefined || value === "") return null;
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  if (typeof value === "number") {
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  const str = value.trim();
  const normalized = NAIVE_DATETIME.test(str) ? `${str}Z` : str;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** BCP-47 locale for the UI language ("he" → he-IL, otherwise en-US). */
export function localeFor(language: string | undefined): string {
  return language?.toLowerCase().startsWith("he") ? "he-IL" : "en-US";
}

const formatterCache = new Map<string, Intl.DateTimeFormat>();

function getFormatter(
  locale: string,
  options: Intl.DateTimeFormatOptions,
): Intl.DateTimeFormat {
  const key = `${locale}|${JSON.stringify(options)}`;
  let fmt = formatterCache.get(key);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat(locale, { timeZone: APP_TIME_ZONE, ...options });
    formatterCache.set(key, fmt);
  }
  return fmt;
}

const FALLBACK = "—";

export function formatDateIL(
  value: DateInput,
  language?: string,
  options: Intl.DateTimeFormatOptions = { year: "numeric", month: "short", day: "numeric" },
): string {
  const d = toDate(value);
  return d ? getFormatter(localeFor(language), options).format(d) : FALLBACK;
}

export function formatTimeIL(value: DateInput, language?: string): string {
  const d = toDate(value);
  return d
    ? getFormatter(localeFor(language), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(d)
    : FALLBACK;
}

export function formatDateTimeIL(value: DateInput, language?: string): string {
  const d = toDate(value);
  return d
    ? getFormatter(localeFor(language), {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      }).format(d)
    : FALLBACK;
}

/** "5 minutes ago" style text, localized. */
export function formatRelativeIL(
  value: DateInput,
  language?: string,
  now: number = Date.now(),
): string {
  const d = toDate(value);
  if (!d) return FALLBACK;
  const diffSec = Math.round((d.getTime() - now) / 1000);
  const abs = Math.abs(diffSec);
  const rtf = new Intl.RelativeTimeFormat(localeFor(language), { numeric: "auto" });
  if (abs < 60) return rtf.format(0, "second");
  if (abs < 3600) return rtf.format(Math.round(diffSec / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diffSec / 3600), "hour");
  if (abs < 86400 * 30) return rtf.format(Math.round(diffSec / 86400), "day");
  return formatDateIL(d, language);
}

// ── Israel-local wall-clock ↔ UTC ───────────────────────────────────────────

const partsFormatter = new Intl.DateTimeFormat("en-US", {
  timeZone: APP_TIME_ZONE,
  hourCycle: "h23",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

interface WallClock {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
}

function israelWallClock(instant: Date): WallClock {
  const out: Record<string, number> = {};
  for (const part of partsFormatter.formatToParts(instant)) {
    if (part.type !== "literal") out[part.type] = parseInt(part.value, 10);
  }
  return {
    year: out.year,
    month: out.month,
    day: out.day,
    hour: out.hour === 24 ? 0 : out.hour,
    minute: out.minute,
    second: out.second,
  };
}

/** Israel's UTC offset (ms) at the given instant, e.g. +2h or +3h. */
function israelOffsetMs(instantMs: number): number {
  const truncated = instantMs - (((instantMs % 1000) + 1000) % 1000);
  const w = israelWallClock(new Date(truncated));
  const asUtc = Date.UTC(w.year, w.month - 1, w.day, w.hour, w.minute, w.second);
  return asUtc - truncated;
}

const pad = (n: number) => String(n).padStart(2, "0");

/**
 * Converts a date ("YYYY-MM-DD") and time ("HH:mm") entered in Israel time
 * into an ISO-8601 UTC string (e.g. "2026-01-14T22:30:00.000Z").
 * Throws on malformed input.
 */
export function israelLocalToUtcIso(date: string, time: string = "00:00"): string {
  const dm = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const tm = /^(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(time);
  if (!dm || !tm) throw new Error(`Invalid date/time: ${date} ${time}`);
  const [y, mo, d] = [Number(dm[1]), Number(dm[2]), Number(dm[3])];
  const [h, mi, s] = [Number(tm[1]), Number(tm[2]), Number(tm[3] ?? 0)];

  const wallAsUtc = Date.UTC(y, mo - 1, d, h, mi, s);
  // Two passes handle instants near a DST switch.
  let utc = wallAsUtc - israelOffsetMs(wallAsUtc);
  const secondOffset = israelOffsetMs(utc);
  utc = wallAsUtc - secondOffset;
  return new Date(utc).toISOString();
}

/**
 * Splits an instant into Israel-local `{ date: "YYYY-MM-DD", time: "HH:mm" }`
 * for edit forms. Returns empty strings for invalid input.
 */
export function utcToIsraelParts(value: DateInput): { date: string; time: string } {
  const d = toDate(value);
  if (!d) return { date: "", time: "" };
  const w = israelWallClock(d);
  return {
    date: `${w.year}-${pad(w.month)}-${pad(w.day)}`,
    time: `${pad(w.hour)}:${pad(w.minute)}`,
  };
}

/** Today's date in Israel as "YYYY-MM-DD" (for date inputs / filters). */
export function israelToday(now: Date = new Date()): string {
  return utcToIsraelParts(now).date;
}

/** Current hour (0-23) in Israel — e.g. for greetings. */
export function israelHour(now: Date = new Date()): number {
  return israelWallClock(now).hour;
}
