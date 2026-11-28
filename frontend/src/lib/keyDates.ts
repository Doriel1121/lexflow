/**
 * Normalises the "dates" lists of a document (AI key dates as objects, rule-based
 * dates as plain ISO strings) into displayable entries. Items without a real
 * calendar date ("null", "NaN-NaN-NaN", relative deadlines with no date) are left
 * out: a dates section should only list dates.
 */
export type KeyDate = { date: string; description: string };

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})/;

function isRealDay(value: string): boolean {
  const match = ISO_DAY.exec(value);
  if (!match) return false;
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const check = new Date(Date.UTC(year, month - 1, day));
  return check.getUTCFullYear() === year && check.getUTCMonth() === month - 1 && check.getUTCDate() === day;
}

export function datedEntries(items: unknown): KeyDate[] {
  if (!Array.isArray(items)) return [];
  const out: KeyDate[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    let raw: unknown = null;
    let description = "";
    if (typeof item === "string") {
      raw = item;
    } else if (item && typeof item === "object") {
      const record = item as Record<string, unknown>;
      raw = record.date;
      description = typeof record.description === "string" ? record.description.trim() : "";
    }
    if (typeof raw !== "string" || !isRealDay(raw.trim())) continue;
    const date = raw.trim().slice(0, 10);
    const key = `${date}|${description}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ date, description });
  }
  return out.sort((a, b) => a.date.localeCompare(b.date));
}
