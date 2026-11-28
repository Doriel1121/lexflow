import { describe, expect, it } from "vitest";
import { datedEntries } from "../../lib/keyDates";

describe("datedEntries", () => {
  it("drops undated and placeholder dates, keeps real ones sorted", () => {
    const result = datedEntries([
      { date: "null", description: "תוך 30 יום" },
      { date: null, description: "מועד הפינוי" },
      { date: "NaN-NaN-NaN", description: "הגשת התב\"ע" },
      { date: "2019-00-00", description: "חתימה" },
      { date: "2027-03-03", description: "דיון" },
      "2027-01-15",
      { date: "2027-02-30", description: "לא קיים" },
    ]);
    expect(result).toEqual([
      { date: "2027-01-15", description: "" },
      { date: "2027-03-03", description: "דיון" },
    ]);
  });

  it("handles missing or malformed lists", () => {
    expect(datedEntries(undefined)).toEqual([]);
    expect(datedEntries({})).toEqual([]);
  });
});
