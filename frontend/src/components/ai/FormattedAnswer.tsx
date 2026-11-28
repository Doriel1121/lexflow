import React, { useMemo } from "react";
import { parseMarkdownLite, type Block, type Inline } from "../../lib/markdownLite";

function renderInline(parts: Inline[]): React.ReactNode {
  return parts.map((part, idx) => {
    switch (part.type) {
      case "strong":
        return (
          <strong key={idx} className="font-semibold text-slate-900">
            {part.text}
          </strong>
        );
      case "em":
        return <em key={idx}>{part.text}</em>;
      case "code":
        return (
          <code key={idx} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.85em]" dir="ltr">
            {part.text}
          </code>
        );
      default:
        return <React.Fragment key={idx}>{part.text}</React.Fragment>;
    }
  });
}

function renderLines(lines: Inline[][], trailing?: React.ReactNode): React.ReactNode {
  return lines.map((line, idx) => (
    <React.Fragment key={idx}>
      {idx > 0 && <br />}
      {renderInline(line)}
      {idx === lines.length - 1 && trailing}
    </React.Fragment>
  ));
}

function renderBlock(block: Block, key: number, trailing?: React.ReactNode): React.ReactNode {
  switch (block.type) {
    case "heading":
      return (
        <p key={key} dir="auto" className="mt-3 font-semibold text-slate-900 first:mt-0">
          {renderInline(block.inline)}
          {trailing}
        </p>
      );
    case "paragraph":
      return (
        <p key={key} dir="auto">
          {renderLines(block.lines, trailing)}
        </p>
      );
    case "quote":
      return (
        <blockquote key={key} dir="auto" className="border-s-2 border-slate-300 ps-3 text-slate-600">
          {renderLines(block.lines, trailing)}
        </blockquote>
      );
    case "list": {
      const ListTag = block.ordered ? "ol" : "ul";
      return (
        <ListTag
          key={key}
          className={`${block.ordered ? "list-decimal" : "list-disc"} space-y-1 ps-5 marker:text-slate-400`}
        >
          {block.items.map((item, idx) => (
            <li key={idx} dir="auto" style={item.depth ? { marginInlineStart: `${item.depth * 1.25}rem` } : undefined}>
              {renderInline(item.inline)}
              {idx === block.items.length - 1 && trailing}
            </li>
          ))}
        </ListTag>
      );
    }
    case "table":
      return (
        <div key={key} className="overflow-x-auto">
          <table className="w-full border-collapse text-sm" dir="auto">
            {block.header && (
              <thead>
                <tr>
                  {block.header.map((cell, idx) => (
                    <th key={idx} className="border border-slate-200 bg-slate-100 px-2 py-1 text-start font-semibold">
                      {renderInline(cell)}
                    </th>
                  ))}
                </tr>
              </thead>
            )}
            <tbody>
              {block.rows.map((row, rIdx) => (
                <tr key={rIdx}>
                  {row.map((cell, cIdx) => (
                    <td key={cIdx} className="border border-slate-200 px-2 py-1 align-top">
                      {renderInline(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {trailing}
        </div>
      );
    case "rule":
      return <hr key={key} className="border-slate-200" />;
  }
}

/**
 * Renders an AI answer's Markdown as formatted text (headings, bold, lists, tables)
 * instead of showing raw "**" and "#" symbols. ``trailing`` (e.g. a streaming
 * cursor) is placed at the end of the last block.
 */
export function FormattedAnswer({ text, trailing }: { text: string; trailing?: React.ReactNode }) {
  const blocks = useMemo(() => parseMarkdownLite(text), [text]);
  if (!blocks.length) return <>{trailing}</>;
  return (
    <div className="space-y-2">
      {blocks.map((block, idx) => renderBlock(block, idx, idx === blocks.length - 1 ? trailing : undefined))}
    </div>
  );
}

export default FormattedAnswer;
