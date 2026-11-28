"""Hebrew, right-to-left A4 pages for Israeli court filings — reportlab only.

Court filings are Hebrew: right-to-left lines, numbers and English kept left-to-right
inside them, A4 paper. reportlab draws glyphs left to right and knows nothing about
bidi, so each line is wrapped in reading order (word widths do not depend on order) and
then converted to visual order with the same conversion the PDF text extractor uses in
reverse (`pdf_text.visual_to_logical` is its own inverse for these rules).

Fonts: Hebrew needs a TTF with Hebrew glyphs (Helvetica has none — the old bundle
rendered empty boxes). `LEGAL_PDF_FONT_PATH` overrides; otherwise the first font found
among common Windows / Linux locations is used (the Docker images install DejaVu).
"""
from __future__ import annotations

import os
import re
from io import BytesIO
from typing import Any, Dict, Iterable, List, Optional, Sequence

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.services.pdf_text import visual_to_logical

FONT = "LexHebrew"
FONT_BOLD = "LexHebrew-Bold"
PAGE_W, PAGE_H = A4
MARGIN_X = 72.0  # 2.54 cm
MARGIN_TOP = 72.0
MARGIN_BOTTOM = 72.0
BODY_SIZE = 12.5
LEADING = 1.55

_FONT_CANDIDATES = (
    ("C:/Windows/Fonts/david.ttf", "C:/Windows/Fonts/davidbd.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSansHebrew-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansHebrew-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/freefont/FreeSans.ttf", "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
)

_HEBREW = re.compile(r"[\u0590-\u05FF]")
_LATIN = re.compile(r"[A-Za-z]")
_NUMBERED = re.compile(r"^(\d{1,3}(?:\.\d{1,2}){0,2})[.)]?\s+(?=\S)")
_CENTERED = re.compile(r"^[-–—\s]*נ\s?ג\s?ד[-–—\s]*$|^[-–—\s]*נגד[-–—\s]*$")


class LegalPdfError(RuntimeError):
    pass


_fonts_ready = False


def ensure_fonts() -> None:
    """Register a Hebrew-capable font pair once per process."""
    global _fonts_ready
    if _fonts_ready:
        return
    from app.core.config import settings

    pairs: List[tuple] = []
    override = (getattr(settings, "LEGAL_PDF_FONT_PATH", "") or "").strip()
    if override:
        pairs.append((override, (getattr(settings, "LEGAL_PDF_FONT_BOLD_PATH", "") or "").strip() or override))
    pairs.extend(_FONT_CANDIDATES)
    for regular, bold in pairs:
        if regular and os.path.isfile(regular):
            pdfmetrics.registerFont(TTFont(FONT, regular))
            pdfmetrics.registerFont(TTFont(FONT_BOLD, bold if bold and os.path.isfile(bold) else regular))
            _fonts_ready = True
            return
    raise LegalPdfError(
        "No Hebrew-capable font found. Install DejaVu (fonts-dejavu-core) or set LEGAL_PDF_FONT_PATH."
    )


def is_rtl(text: str) -> bool:
    """Hebrew documents are right-to-left; only a line with Latin letters and no Hebrew is LTR."""
    return not (_LATIN.search(text or "") and not _HEBREW.search(text or ""))


def to_visual(line: str) -> str:
    return visual_to_logical(line) if is_rtl(line) else line


def _width(text: str, font: str, size: float) -> float:
    return pdfmetrics.stringWidth(text, font, size)


def wrap(text: str, font: str, size: float, width: float) -> List[str]:
    """Greedy word wrap in reading order. A single word wider than the line is split."""
    lines: List[str] = []
    current = ""
    for word in (text or "").split():
        while _width(word, font, size) > width and len(word) > 1:
            cut = len(word)
            while cut > 1 and _width(word[:cut], font, size) > width:
                cut -= 1
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:cut])
            word = word[cut:]
        candidate = f"{current} {word}".strip()
        if not current or _width(candidate, font, size) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


class RtlPage:
    """A small flowing-text layout engine on a reportlab canvas."""

    def __init__(self) -> None:
        ensure_fonts()
        self.buffer = BytesIO()
        self.canvas = canvas.Canvas(self.buffer, pagesize=A4)
        self.canvas.setTitle("LexFlow court filing")
        self.left = MARGIN_X
        self.right = PAGE_W - MARGIN_X
        self.y = PAGE_H - MARGIN_TOP

    # ── primitives ────────────────────────────────────────────────────────
    def new_page(self) -> None:
        self.canvas.showPage()
        self.y = PAGE_H - MARGIN_TOP

    def ensure_room(self, height: float) -> None:
        if self.y - height < MARGIN_BOTTOM:
            self.new_page()

    def space(self, height: float) -> None:
        self.y -= height

    def draw_line(self, line: str, *, font: str, size: float, align: str, x_left: float, x_right: float,
                  justify: bool = False, underline: bool = False) -> None:
        """Draw one line. `align` is relative to the line's direction: start | center | end."""
        rtl = is_rtl(line)
        visual = to_visual(line)
        c = self.canvas
        c.setFont(font, size)
        width = _width(visual, font, size)
        if justify and " " in visual.strip():
            words = visual.split(" ")
            gap = (x_right - x_left - sum(_width(w, font, size) for w in words)) / max(1, len(words) - 1)
            if gap < _width(" ", font, size) * 3:  # only stretch lines that are nearly full
                x = x_left
                for word in words:
                    c.drawString(x, self.y, word)
                    x += _width(word, font, size) + gap
                return
        if align == "center":
            x = (x_left + x_right - width) / 2
        elif (align == "start") == rtl:
            x = x_right - width
        else:
            x = x_left
        c.drawString(x, self.y, visual)
        if underline:
            c.setLineWidth(0.6)
            c.line(x, self.y - 2.5, x + width, self.y - 2.5)

    # ── blocks ────────────────────────────────────────────────────────────
    def paragraph(self, text: str, *, size: float = BODY_SIZE, bold: bool = False, align: str = "justify",
                  indent: float = 0.0, space_after: float = 7.0, underline: bool = False,
                  number: Optional[str] = None) -> None:
        font = FONT_BOLD if bold else FONT
        line_h = size * LEADING
        for part_index, part in enumerate((text or "").split("\n")):
            rtl = is_rtl(part) if part.strip() else is_rtl(text)
            x_left = self.left + (0 if rtl else indent)
            x_right = self.right - (indent if rtl else 0)
            lines = wrap(part, font, size, x_right - x_left)
            for i, line in enumerate(lines):
                self.ensure_room(line_h)
                if number and part_index == 0 and i == 0:
                    self.canvas.setFont(font, size)
                    marker = f"{number}."
                    if rtl:
                        # In a Hebrew line the period sits to the number's left: "1." reads ".1".
                        self.canvas.drawRightString(self.right, self.y, to_visual(marker))
                    else:
                        self.canvas.drawString(self.left, self.y, marker)
                last = i == len(lines) - 1
                self.draw_line(
                    line, font=font, size=size, x_left=x_left, x_right=x_right,
                    align="start" if align == "justify" else align,
                    justify=align == "justify" and not last, underline=underline,
                )
                self.y -= line_h
        self.y -= space_after

    def heading(self, text: str, *, size: float = 15.0, underline: bool = True) -> None:
        self.ensure_room(size * 3)
        self.space(4)
        self.paragraph(text, size=size, bold=True, align="center", underline=underline, space_after=12)

    def finish(self) -> bytes:
        self.canvas.showPage()
        self.canvas.save()
        return self.buffer.getvalue()


# ── TipTap → pages ────────────────────────────────────────────────────────
def _node_text(node: Dict[str, Any]) -> str:
    if node.get("type") == "text":
        return node.get("text", "")
    if node.get("type") == "hardBreak":
        return "\n"
    return "".join(_node_text(child) for child in node.get("content") or [])


def _all_bold(node: Dict[str, Any]) -> bool:
    texts = [n for n in node.get("content") or [] if n.get("type") == "text" and (n.get("text") or "").strip()]
    return bool(texts) and all(any(m.get("type") == "bold" for m in n.get("marks") or []) for n in texts)


def _clean(text: str) -> str:
    """Drop markdown bold markers the model may leave; underscores are kept (signature
    lines "________" and form blanks are content)."""
    return re.sub(r"\*\*", "", text or "").strip()


def tiptap_blocks(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten a TipTap document into renderable blocks."""
    blocks: List[Dict[str, Any]] = []
    for node in (doc or {}).get("content") or []:
        kind = node.get("type")
        if kind == "heading":
            blocks.append({"kind": "heading", "level": (node.get("attrs") or {}).get("level", 1),
                           "text": _clean(_node_text(node))})
        elif kind == "paragraph":
            text = _clean(_node_text(node))
            if text:
                blocks.append({"kind": "paragraph", "text": text, "bold": _all_bold(node)})
        elif kind in ("bulletList", "orderedList"):
            for index, item in enumerate(node.get("content") or [], start=1):
                text = _clean(_node_text(item))
                if text:
                    marker = str(index) if kind == "orderedList" else "•"
                    blocks.append({"kind": "item", "marker": marker, "text": text})
        elif kind == "blockquote":
            text = _clean(_node_text(node))
            if text:
                blocks.append({"kind": "quote", "text": text})
    return blocks


def render_pleading(content_json: Dict[str, Any]) -> bytes:
    """The approved pleading as court pages (A4, right-to-left, numbered paragraphs)."""
    page = RtlPage()
    blocks = tiptap_blocks(content_json)
    if not blocks:
        raise LegalPdfError("The approved draft is empty.")
    for block in blocks:
        text = block["text"]
        if block["kind"] == "heading":
            page.heading(text, size=15.0 if block.get("level", 1) <= 1 else 13.5,
                         underline=block.get("level", 1) <= 1)
        elif block["kind"] == "item":
            page.paragraph(text, number=block["marker"] if block["marker"] != "•" else None,
                           indent=24.0)
        elif block["kind"] == "quote":
            page.paragraph(text, indent=36.0, size=BODY_SIZE - 0.5)
        elif _CENTERED.match(text):
            page.paragraph(text, align="center", bold=True)
        else:
            numbered = _NUMBERED.match(text)
            if numbered:
                page.paragraph(text[numbered.end():], number=numbered.group(1), indent=28.0,
                               bold=block.get("bold", False))
            else:
                # Header lines (court, parties) and the signature block stay unjustified.
                short = "\n" in text or len(text) < 70
                page.paragraph(text, align="start" if short else "justify", bold=block.get("bold", False))
    return page.finish()


def render_text_document(title: str, text: str) -> bytes:
    """A Word/text exhibit converted to pages (text only — flagged for the lawyer to check)."""
    page = RtlPage()
    if title:
        page.heading(title, size=13.5, underline=False)
    for para in re.split(r"\n\s*\n", text or ""):
        if para.strip():
            page.paragraph(para.strip(), align="justify")
    return page.finish()


def render_exhibit_cover(number: str, description: str, case_line: str = "") -> bytes:
    """Cover sheet before each exhibit: "נספח 3" and what it is."""
    page = RtlPage()
    if case_line:
        page.paragraph(case_line, size=10.5, align="start", space_after=0)
    page.y = PAGE_H / 2 + 60
    page.paragraph(f"נספח {number}", size=30, bold=True, align="center", space_after=18)
    if description:
        page.paragraph(description, size=14, align="center")
    return page.finish()


def render_exhibit_index(rows: Sequence[Dict[str, Any]], *, title: str = "תוכן עניינים – נספחים",
                         header_lines: Iterable[str] = ()) -> bytes:
    """Regulation 15 index: exhibit number, description, page — right-to-left table."""
    page = RtlPage()
    for line in header_lines:
        if line:
            page.paragraph(line, size=11, align="start", space_after=2)
    page.space(10)
    page.heading(title, size=15.0)
    col_number, col_page = 70.0, 60.0
    x_number_right = page.right
    x_desc_right = page.right - col_number
    x_desc_left = page.left + col_page
    size = 12.0
    line_h = size * LEADING

    def rule() -> None:
        page.canvas.setLineWidth(0.5)
        page.canvas.line(page.left, page.y + line_h * 0.6, page.right, page.y + line_h * 0.6)

    def row(number: str, description: str, pages: str, bold: bool = False) -> None:
        font = FONT_BOLD if bold else FONT
        lines = wrap(description, font, size, x_desc_right - x_desc_left - 12)
        page.ensure_room(line_h * len(lines) + 6)
        rule()
        page.canvas.setFont(font, size)
        page.canvas.drawRightString(x_number_right - 6, page.y, to_visual(number))
        page.canvas.drawString(page.left + 6, page.y, to_visual(pages))
        for i, text in enumerate(lines):
            page.draw_line(text, font=font, size=size, align="start", x_left=x_desc_left, x_right=x_desc_right - 6)
            if i < len(lines) - 1:
                page.y -= line_h
        page.y -= line_h

    row("מס'", "שם הנספח", "עמוד", bold=True)
    for item in rows:
        row(str(item["number"]), str(item.get("label") or ""), str(item.get("page") or ""))
    rule()
    return page.finish()


def image_to_pdf(data: bytes) -> bytes:
    """An image exhibit (scan, photo) placed on an A4 page, scaled to fit the margins."""
    image = ImageReader(BytesIO(data))
    width, height = image.getSize()
    box_w, box_h = PAGE_W - 2 * 36, PAGE_H - 2 * 36
    scale = min(box_w / width, box_h / height, 1.0 if width < box_w and height < box_h else 10.0)
    draw_w, draw_h = width * scale, height * scale
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    c.drawImage(image, (PAGE_W - draw_w) / 2, (PAGE_H - draw_h) / 2, draw_w, draw_h)
    c.showPage()
    c.save()
    return buffer.getvalue()


def stamp_page_numbers(data: bytes, first_number: int = 1) -> bytes:
    """Consecutive page numbers, bottom centre, across the whole package."""
    reader = PdfReader(BytesIO(data))
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        width, height = float(page.mediabox.width), float(page.mediabox.height)
        overlay = BytesIO()
        c = canvas.Canvas(overlay, pagesize=(width, height))
        c.setFont("Helvetica", 10)
        c.drawCentredString(width / 2, 28, str(first_number + index))
        c.save()
        overlay.seek(0)
        page.merge_page(PdfReader(overlay).pages[0])
        writer.add_page(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def has_text_layer(data: bytes, sample_pages: int = 3) -> bool:
    """False for scanned PDFs (no extractable text): the court cannot search them."""
    try:
        reader = PdfReader(BytesIO(data))
        pages = reader.pages[: max(1, sample_pages)]
        chars = sum(len((p.extract_text() or "").strip()) for p in pages)
        return chars >= 20 * len(pages)
    except Exception:
        return False


def is_encrypted(data: bytes) -> bool:
    try:
        reader = PdfReader(BytesIO(data))
        if not reader.is_encrypted:
            return False
        return not reader.decrypt("")
    except Exception:
        return True
