import { describe, expect, it } from "vitest";
import { markdownToPlainText, parseInline, parseMarkdownLite } from "../../lib/markdownLite";

describe("parseInline", () => {
  it("turns **bold** into a strong part without the asterisks", () => {
    expect(parseInline("שטח של **שטח נוסף** בבניין")).toEqual([
      { type: "text", text: "שטח של " },
      { type: "strong", text: "שטח נוסף" },
      { type: "text", text: " בבניין" },
    ]);
  });

  it("hides a half-streamed bold marker instead of showing raw symbols", () => {
    expect(parseInline("המועד הוא **15/01")).toEqual([{ type: "text", text: "המועד הוא 15/01" }]);
  });

  it("keeps lone asterisks and arithmetic intact", () => {
    expect(parseInline("2 * 3 = 6")).toEqual([{ type: "text", text: "2 * 3 = 6" }]);
  });

  it("supports italics and inline code", () => {
    expect(parseInline("*הערה* ו-`סעיף 5`")).toEqual([
      { type: "em", text: "הערה" },
      { type: "text", text: " ו-" },
      { type: "code", text: "סעיף 5" },
    ]);
  });
});

describe("parseMarkdownLite", () => {
  const answer = [
    "**עובדות מהמסמכים:**",
    "",
    "- **מועדים:**",
    "  - הגשת כתב הגנה: 15/01/2027.",
    "",
    "- **סכומים:** 12,000 ש\"ח.",
    "",
    "### ניתוח",
    "המועד היחיד הוא **15/01/2027**.",
    "שורה שנייה.",
  ].join("\n");

  it("builds headings, one nested list, and a paragraph", () => {
    const blocks = parseMarkdownLite(answer);
    expect(blocks.map((b) => b.type)).toEqual(["heading", "list", "heading", "paragraph"]);
    const list = blocks[1];
    expect(list.type === "list" && list.items.map((i) => i.depth)).toEqual([0, 1, 0]);
    const paragraph = blocks[3];
    expect(paragraph.type === "paragraph" && paragraph.lines.length).toBe(2);
  });

  it("parses a table with a header row", () => {
    const blocks = parseMarkdownLite("| מועד | פעולה |\n|---|---|\n| 15/01/2027 | הגשה |");
    expect(blocks).toHaveLength(1);
    const table = blocks[0];
    expect(table.type).toBe("table");
    if (table.type === "table") {
      expect(table.header?.map((cell) => cell[0].text)).toEqual(["מועד", "פעולה"]);
      expect(table.rows).toHaveLength(1);
    }
  });

  it("numbered lists are ordered", () => {
    const blocks = parseMarkdownLite("1. ראשון\n2. שני");
    expect(blocks[0].type === "list" && blocks[0].ordered).toBe(true);
  });
});

describe("markdownToPlainText", () => {
  it("produces clean text with no Markdown symbols", () => {
    const plain = markdownToPlainText("**כותרת:**\n- **פריט** ראשון\n# עוד");
    expect(plain).not.toMatch(/\*|#/);
    expect(plain).toContain("כותרת:");
    expect(plain).toContain("• פריט ראשון");
  });
});
