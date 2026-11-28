/**
 * Minimal Markdown parser for AI answers (bold, italics, code, headings, lists,
 * quotes, tables). It returns plain data, never HTML, so rendering it with React
 * cannot inject markup. While an answer is still streaming, a half-written marker
 * ("**מוע") is hidden instead of being shown as raw asterisks.
 */

export type Inline = { type: "text" | "strong" | "em" | "code"; text: string };

export type ListItem = { inline: Inline[]; depth: number };

export type Block =
  | { type: "heading"; inline: Inline[] }
  | { type: "paragraph"; lines: Inline[][] }
  | { type: "list"; ordered: boolean; items: ListItem[] }
  | { type: "quote"; lines: Inline[][] }
  | { type: "table"; header: Inline[][] | null; rows: Inline[][][] }
  | { type: "rule" };

const INLINE_TOKEN =
  /(\*\*|__)(?=\S)([\s\S]+?)(?<=\S)\1|`([^`\n]+)`|(?<![\w*])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![\w*])/g;

function cleanText(text: string): string {
  // Unmatched bold markers (mid-stream or malformed) are dropped rather than shown.
  return text.replace(/\*\*|__/g, "");
}

export function parseInline(source: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  const push = (type: Inline["type"], text: string) => {
    if (!text) return;
    const prev = out[out.length - 1];
    if (prev && prev.type === type && type === "text") prev.text += text;
    else out.push({ type, text });
  };
  for (const match of source.matchAll(INLINE_TOKEN)) {
    const at = match.index ?? 0;
    push("text", cleanText(source.slice(last, at)));
    if (match[2] !== undefined) push("strong", cleanText(match[2]));
    else if (match[3] !== undefined) push("code", match[3]);
    else if (match[4] !== undefined) push("em", cleanText(match[4]));
    last = at + match[0].length;
  }
  push("text", cleanText(source.slice(last)));
  return out;
}

const HEADING = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/;
const BOLD_LINE = /^\s*(?:\*\*|__)([^*_]+?)(?:\*\*|__)\s*(:?)\s*$/;
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const BULLET = /^(\s*)[-*+•]\s+(.*)$/;
const NUMBERED = /^(\s*)\d{1,3}[.)]\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function tableCells(line: string): Inline[][] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => parseInline(cell.trim()));
}

export function parseMarkdownLite(source: string): Block[] {
  const lines = (source || "").replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let paragraph: Inline[][] | null = null;
  let list: Extract<Block, { type: "list" }> | null = null;
  let quote: Inline[][] | null = null;

  const flushParagraph = () => {
    if (paragraph && paragraph.length) blocks.push({ type: "paragraph", lines: paragraph });
    paragraph = null;
  };
  const closeList = () => {
    if (list) blocks.push(list);
    list = null;
  };
  const closeQuote = () => {
    if (quote && quote.length) blocks.push({ type: "quote", lines: quote });
    quote = null;
  };
  const closeAll = () => {
    flushParagraph();
    closeList();
    closeQuote();
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) {
      // A blank line ends a paragraph; lists stay open so "- a\n\n- b" is one list.
      flushParagraph();
      closeQuote();
      continue;
    }

    if (TABLE_ROW.test(line)) {
      closeAll();
      const group: string[] = [];
      while (i < lines.length && TABLE_ROW.test(lines[i])) group.push(lines[i++]);
      i--;
      const hasHeader = group.length > 1 && TABLE_SEPARATOR.test(group[1]);
      const body = group.filter((row, idx) => !(hasHeader && idx === 1) && !TABLE_SEPARATOR.test(row));
      blocks.push({
        type: "table",
        header: hasHeader ? tableCells(group[0]) : null,
        rows: (hasHeader ? body.slice(1) : body).map(tableCells),
      });
      continue;
    }

    if (RULE.test(line)) {
      closeAll();
      blocks.push({ type: "rule" });
      continue;
    }

    const heading = HEADING.exec(line) ?? BOLD_LINE.exec(line);
    if (heading) {
      closeAll();
      blocks.push({ type: "heading", inline: parseInline(heading[1] + (heading[2] ?? "")) });
      continue;
    }

    const bullet = BULLET.exec(line);
    const numbered = bullet ? null : NUMBERED.exec(line);
    if (bullet || numbered) {
      flushParagraph();
      closeQuote();
      const match = (bullet ?? numbered) as RegExpExecArray;
      const ordered = Boolean(numbered);
      const depth = Math.min(3, Math.floor(match[1].replace(/\t/g, "  ").length / 2));
      if (list && list.ordered !== ordered && depth === 0) closeList();
      if (!list) list = { type: "list", ordered, items: [] };
      list.items.push({ inline: parseInline(match[2]), depth });
      continue;
    }

    const quoted = QUOTE.exec(line);
    if (quoted) {
      flushParagraph();
      closeList();
      quote = quote ?? [];
      quote.push(parseInline(quoted[1]));
      continue;
    }

    // Indented continuation of the previous list item.
    if (list && /^\s{2,}\S/.test(line) && !paragraph) {
      const items: ListItem[] = (list as Extract<Block, { type: "list" }>).items;
      const lastItem = items[items.length - 1];
      lastItem.inline.push({ type: "text", text: " " }, ...parseInline(line.trim()));
      continue;
    }

    closeList();
    closeQuote();
    paragraph = paragraph ?? [];
    paragraph.push(parseInline(line.trim()));
  }
  closeAll();
  return blocks;
}

/** Plain text without Markdown markers (for copying, previews, screen readers). */
export function markdownToPlainText(source: string): string {
  return parseMarkdownLite(source)
    .map((block) => {
      const text = (inline: Inline[]) => inline.map((part) => part.text).join("");
      switch (block.type) {
        case "heading":
          return text(block.inline);
        case "paragraph":
        case "quote":
          return block.lines.map(text).join("\n");
        case "list":
          return block.items
            .map((item, idx) => `${"  ".repeat(item.depth)}${block.ordered ? `${idx + 1}.` : "•"} ${text(item.inline)}`)
            .join("\n");
        case "table":
          return [block.header, ...block.rows]
            .filter((row): row is Inline[][] => Boolean(row))
            .map((row) => row.map(text).join(" | "))
            .join("\n");
        case "rule":
          return "";
      }
    })
    .filter(Boolean)
    .join("\n\n");
}
