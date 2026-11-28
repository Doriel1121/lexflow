"""RTL-aware PDF text-layer reconstruction (glyph-per-object PDFs, e.g. Chrome "Print to PDF").

Regression for a Hebrew contract whose text layer came out one letter per line with no
spaces ("ב\\nח\\nו\\nד\\nש"), so the AI analysed unreadable text.
"""
from app.services.pdf_text import build_line, learn_glyph_widths, text_layer_is_fragmented

FONT = 20.0
ADVANCE = 10.0  # glyph width: 0.5 em
SPACE = 6.0  # word gap: 0.3 em


def _visual_line(words_left_to_right, *, width_error: float = 0.0, ty: float = 700.0):
    """Glyphs as a PDF stores them: each one positioned separately, left to right as
    displayed. ``width_error`` makes the font-table width wrong (as with Type3 fonts)."""
    glyphs, x = [], 100.0
    for word in words_left_to_right:
        for char in word:
            glyphs.append({
                "text": char, "tx": x, "displaced_tx": x + ADVANCE - width_error,
                "font_size": FONT, "font_height": FONT, "ty": ty,
            })
            x += ADVANCE
        x += SPACE
    return glyphs


def test_hebrew_line_is_read_right_to_left_with_numbers_left_to_right():
    # Displayed (left to right): "עולם 2026 שלום" → logical reading: "שלום 2026 עולם".
    line = _visual_line(["םלוע", "2026", "םולש"])
    assert build_line(line, {}) == "שלום 2026 עולם"


def test_mirrored_brackets_are_restored():
    line = _visual_line(["(ןלהל)"])
    assert build_line(line, {}) == "(להלן)"


def test_learned_widths_fix_wrong_font_widths():
    # Font tables claim glyphs are 0.3 em narrower than they are, which would put a
    # "space" between every pair of letters; widths learned from the layout fix it.
    # Widths are learned from letters that sit inside words somewhere in the document
    # ("שעון", "לשם" put ע and ש mid-word), as in any real text.
    lines = [_visual_line(["םלוע", "םולש"], width_error=6.0, ty=700.0 - 30 * i) for i in range(3)]
    lines += [_visual_line(["ןועש", "םשל"], width_error=6.0, ty=500.0 - 30 * i) for i in range(3)]
    assert build_line(lines[0], {}) != "שלום עולם"  # naive widths split the words
    widths = learn_glyph_widths(lines)
    assert build_line(lines[0], widths) == "שלום עולם"
    assert build_line(lines[3], widths) == "לשם שעון"


def test_english_lines_stay_left_to_right():
    line = _visual_line(["Tel", "Aviv", "2026"])
    assert build_line(line, {}) == "Tel Aviv 2026"


def test_form_blanks_are_collapsed():
    line = _visual_line(["____", "םויב"])
    assert build_line(line, {}) == "ביום ____"


def test_phrase_runs_in_visual_order_are_converted_to_reading_order():
    # Edge/Skia store whole phrases per run, drawn left to right (visual order).
    line = [
        {"text": "05.01.2027", "tx": 100.0, "displaced_tx": 190.0, "font_size": FONT},
        {"text": "םויל דע הנגה בתכ שיגת תעבתנה .2", "tx": 196.0, "displaced_tx": 480.0, "font_size": FONT},
    ]
    assert build_line(line, {}) == "2. הנתבעת תגיש כתב הגנה עד ליום 05.01.2027"


def test_visual_to_logical_keeps_numbers_and_latin_words_left_to_right():
    from app.services.pdf_text import visual_to_logical

    assert visual_to_logical("304 םלואב ,09:30 העשב") == "בשעה 09:30, באולם 304"
    assert visual_to_logical("Tel Aviv-ב") == "ב-Tel Aviv"


def test_numbers_torn_out_of_sentences_are_detected():
    from app.services.pdf_text import text_layer_is_misordered

    broken = "הנתבעת תגיש כתב הגנה עד ליום2 . לא יינתנו ארכות05.01.2027 " * 10
    fine = "הנתבעת תגיש כתב הגנה עד ליום 05.01.2027. לא יינתנו ארכות נוספות. " * 10
    assert text_layer_is_misordered(broken)
    assert not text_layer_is_misordered(fine)


def test_fragmented_text_layer_is_detected():
    one_letter_per_line = "\n".join("בחודש ביום בראשון לציון שנערך ונחתם".replace(" ", ""))
    assert text_layer_is_fragmented(one_letter_per_line)
    normal = "\n".join(["שנערך ונחתם בראשון לציון ביום ____ בחודש ____ 2026"] * 30)
    assert not text_layer_is_fragmented(normal)
    assert not text_layer_is_fragmented("קצר")  # too little text to judge
