"""Right-to-left-aware reconstruction of a PDF text layer.

Some generators — notably Chrome/Skia "Print to PDF", which is how many Google Docs and
web-exported Hebrew contracts are produced — place every glyph as its own text object
and emit no space characters. pypdf's plain extraction then yields one letter per line
with no word boundaries, and its layout mode lays Hebrew out left-to-right (every word
reversed). Neither is usable for analysis.

This module rebuilds the text from glyph positions instead:
  * glyphs are grouped into lines by baseline (pypdf's layout-mode grouping);
  * Hebrew lines are read right-to-left, with runs of digits/Latin kept left-to-right
    (visual → logical order) and mirrored brackets restored;
  * word breaks come from real gaps between glyphs. Font width tables in these PDFs
    are often wrong (Type3 fonts), so each character's width is learned from the
    document itself: inside a word letters touch, so the low quantile of the distance
    from one glyph to the next is that glyph's width.

It relies on pypdf's layout-mode internals (pinned in requirements.txt); any failure
returns None and the caller falls back to OCR.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_HEBREW = re.compile(r"[֐-׿]")
_LATIN = re.compile(r"[A-Za-z]")
_MIRROR = str.maketrans("()[]{}<>", ")(][}{><")
# A gap wider than this (in em) between glyphs is a space. Inside words gaps are 0–0.04 em
# (positions are quantised); justified lines compress word gaps to about 0.12 em.
_WORD_GAP_EM = 0.10
_PARAGRAPH_GAP = 1.35  # a vertical gap this many times the page's normal line gap starts a paragraph


def text_layer_is_fragmented(text: str) -> bool:
    """True when extracted text is mostly one character per line or has no word
    structure — the signature of a glyph-per-object PDF read in plain mode."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip() and "Page Break" not in line]
    if len(lines) < 20:
        return False
    single = sum(1 for line in lines if len(line) == 1)
    words = (text or "").split()
    avg_word = sum(len(w) for w in words) / max(1, len(words))
    return single / len(lines) > 0.3 or avg_word < 1.8


_GLUED = re.compile(r"[א-ת][0-9]|[0-9][א-ת]")


def misorder_score(text: str) -> float:
    """Numbers stuck to Hebrew words, per 1,000 characters. Correct Hebrew text almost
    never does this ("ליום 05.01.2027"); plain extraction of visual-order PDFs does it
    constantly ("ליום2", "34567-08-26ת"א") because numbers end up in the wrong place."""
    return 1000.0 * len(_GLUED.findall(text or "")) / max(1, len(text or ""))


def text_layer_is_misordered(text: str) -> bool:
    return len((text or "").strip()) >= 200 and misorder_score(text) > 2.0


def learn_glyph_widths(lines: List[List[Dict[str, Any]]]) -> Dict[str, float]:
    """Width of each character in em, from glyph-to-glyph advances in the document."""
    samples: Dict[str, List[float]] = defaultdict(list)
    for items in lines:
        visual = sorted((g for g in items if len(g.get("text") or "") == 1), key=lambda g: g["tx"])
        for cur, nxt in zip(visual, visual[1:]):
            size = max(float(cur.get("font_size") or 0.0), 1e-6)
            advance = (nxt["tx"] - cur["tx"]) / size
            if 0 < advance < 1.5:
                samples[cur["text"]].append(advance)
    widths: Dict[str, float] = {}
    for char, values in samples.items():
        if len(values) >= 3:
            values.sort()
            widths[char] = values[max(0, int(len(values) * 0.2) - 1)]
    return widths


def _right_edge(glyph: Dict[str, Any], widths: Dict[str, float]) -> float:
    text = glyph.get("text") or ""
    width = widths.get(text) if len(text) == 1 else None
    if width is not None:
        return glyph["tx"] + width * float(glyph.get("font_size") or 0.0)
    return float(glyph.get("displaced_tx", glyph["tx"]))


# A left-to-right run inside a Hebrew line: digits/Latin, with joiners (".", ",", "/",
# ":", "-", "%") between them, and single spaces only between Latin words.
_LTR_RUN = re.compile(
    r"[0-9A-Za-z](?:[0-9A-Za-z]|[.,/:\-%](?=[0-9A-Za-z])|[ ](?=[A-Za-z])(?<=[A-Za-z] ))*"
)


def visual_to_logical(line: str) -> str:
    """Convert a right-to-left line from visual (drawn, left-to-right) order to reading
    order: reverse it, keep numbers and Latin words left-to-right, restore brackets."""
    reversed_line = line[::-1]
    out: List[str] = []
    last = 0
    for match in _LTR_RUN.finditer(reversed_line):
        out.append(reversed_line[last:match.start()].translate(_MIRROR))
        out.append(match.group()[::-1])
        last = match.end()
    out.append(reversed_line[last:].translate(_MIRROR))
    return "".join(out)


def build_line(items: List[Dict[str, Any]], widths: Dict[str, float]) -> str:
    """Assemble one line of text runs ({"text", "tx", "displaced_tx", "font_size"}).

    PDFs draw glyphs left to right, so runs hold Hebrew in visual order whether each run
    is one glyph (Chrome "Print to PDF") or a whole phrase (Edge, many other tools). The
    line is rebuilt in visual order and then converted to reading order as a whole."""
    items = [g for g in items if g.get("text")]
    if not items:
        return ""
    visual: List[str] = []
    prev = None
    for run in sorted(items, key=lambda g: g["tx"]):
        if prev is not None:
            distance = run["tx"] - _right_edge(prev, widths)
            if distance > _WORD_GAP_EM * max(float(run.get("font_size") or 0.0), 1.0):
                visual.append(" ")
        visual.append(run["text"])
        prev = run
    line = re.sub(r"[ \t]{2,}", " ", "".join(visual)).strip()
    rtl = len(_HEBREW.findall(line)) >= max(1, len(_LATIN.findall(line)))
    if rtl:
        line = visual_to_logical(line)
    line = re.sub(r"(?:_\s*){3,}", "____", line)  # form blanks
    return re.sub(r"[ \t]{2,}", " ", line).strip()


def _page_lines(page) -> List[List[Dict[str, Any]]]:
    from pypdf._text_extraction import _layout_mode
    from pypdf.generic import ContentStream

    contents = page.get("/Contents")
    if contents is None:
        return []
    fonts = page._layout_mode_fonts()
    ops = iter(ContentStream(contents.get_object(), page.pdf, "bytes").operations)
    groups = _layout_mode.text_show_operations(ops, fonts, True, None)
    if not groups:
        return []
    # Insertion order of the grouping is top-to-bottom reading order.
    return list(_layout_mode.y_coordinate_groups(groups, None).values())


def extract_rtl_aware_text(reader, page_break: str) -> Optional[Tuple[str, int]]:
    """Rebuild the whole document's text, or None if pypdf's internals are unavailable."""
    try:
        pages = [_page_lines(page) for page in reader.pages]
    except Exception as exc:
        logger.info("RTL-aware PDF extraction unavailable (%s)", type(exc).__name__)
        return None
    widths = learn_glyph_widths([line for page in pages for line in page])

    page_texts: List[str] = []
    for lines in pages:
        built = [(build_line(items, widths), float(items[0].get("ty") or 0.0)) for items in lines if items]
        built = [(text, ty) for text, ty in built if text]
        gaps = sorted(abs(a[1] - b[1]) for a, b in zip(built, built[1:]) if abs(a[1] - b[1]) > 0)
        # A paragraph starts where the vertical gap is clearly larger than this page's normal
        # line spacing (documents use anything from single to double spacing).
        normal_gap = gaps[len(gaps) // 2] if gaps else 0.0
        out: List[str] = []
        prev_ty: Optional[float] = None
        for text, ty in built:
            if prev_ty is not None and normal_gap and abs(prev_ty - ty) > _PARAGRAPH_GAP * normal_gap:
                out.append("")  # paragraph break, so chunking keeps clauses together
            out.append(text)
            prev_ty = ty
        page_texts.append("\n".join(out))
    return page_break.join(page_texts), len(pages)
