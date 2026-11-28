"""Deterministic extraction of Israeli legal identifiers (Hebrew + English).

Complements LLM extraction with high-precision rules a model can get wrong:
  * dates — Israeli documents are DAY-first (05/03/2025 = 5 March), ISO stays ISO
  * Israeli ID numbers (ת"ז) with check-digit validation
  * company / partnership / non-profit numbers (ח"פ, ש"מ, ע"ר)
  * court case numbers (ת"א 12345-06-23, ע"א 1234/20, בג"ץ 5678/19, ...)
  * NIS amounts (₪, ש"ח, שקלים, NIS)
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from app.services.ai_policy import is_valid_israeli_id

# Hebrew abbreviations use either ASCII quotes or Hebrew gershayim/geresh.
_Q = "[\"'״׳”’]"

# ── Dates ─────────────────────────────────────────────────────────────────
_ISO = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?$")


def parse_legal_date(value: Optional[str]) -> Optional[datetime]:
    """Parse a date as written in Israeli legal documents (day-first), keeping ISO
    strings (YYYY-MM-DD) unambiguous. Returns None if unparseable."""
    if not value:
        return None
    text = str(value).strip()
    # A bare year ("2019") is not a date; dateparser would invent a month and day.
    if re.fullmatch(r"\d{1,4}", text):
        return None
    iso = _ISO.match(text)
    if iso:
        try:
            return datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    import dateparser

    return dateparser.parse(
        text,
        languages=["he", "en"],
        settings={"DATE_ORDER": "DMY", "PREFER_DAY_OF_MONTH": "first", "RETURN_AS_TIMEZONE_AWARE": False},
    )


# ── Identifiers ───────────────────────────────────────────────────────────
_ID_CONTEXT = re.compile(
    rf"(?:ת{_Q}?ז|תעודת\s+זהות|מס(?:פר)?{_Q}?\s*זהות|ID\s*(?:No\.?|number)?)\s*[:.]?\s*(\d{{5,9}})",
    re.IGNORECASE,
)
_COMPANY = re.compile(
    rf"(?P<kind>ח{_Q}?\s?פ|ח\.פ\.?|ש{_Q}?\s?מ|ע{_Q}?\s?ר|מספר\s+חברה|company\s+(?:no\.?|number))\s*[:.]?\s*(?P<num>5\d(?:[\s-]?\d){{7}})",
    re.IGNORECASE,
)
_COURT_PREFIXES = (
    "בג" + _Q + "[צץ]",
    "דנ" + _Q + "[אפ]",
    "רע" + _Q + "[אפ]",
    "ע" + _Q + "[אפע]",
    "עע" + _Q + "מ",
    "עת" + _Q + "מ",
    "ת" + _Q + "[אפקצ]",
    "תא" + _Q + "[מק]",
    "ה" + _Q + "פ",
    "בש" + _Q + "א",
    "סע" + _Q + "ש",
    "תמ" + _Q + "ש",
    "עמ" + _Q + "ש",
    "פר" + _Q + "ק",
    "ת" + _Q + "ט",
)
_CASE_NUMBER = re.compile(
    r"(?P<prefix>" + "|".join(_COURT_PREFIXES) + r")\s*(?:\([^)]{1,30}\)\s*)?(?P<num>\d{1,6}(?:[-/]\d{2}){1,2})"
)
_AMOUNT = re.compile(
    rf"(?:(?:₪|NIS|ש{_Q}ח)\s*(?P<a1>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?))"
    rf"|(?:(?P<a2>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:₪|ש{_Q}ח|שקלים(?:\s+חדשים)?|ש\.ח\.?|NIS))",
    re.IGNORECASE,
)


def extract_israeli_ids(text: str) -> list[str]:
    out: list[str] = []
    for match in _ID_CONTEXT.finditer(text or ""):
        digits = match.group(1).zfill(9)
        if is_valid_israeli_id(digits) and digits not in out:
            out.append(digits)
    return out


def extract_company_numbers(text: str) -> list[dict]:
    out: list[dict] = []
    seen = set()
    for match in _COMPANY.finditer(text or ""):
        number = re.sub(r"\D", "", match.group("num"))
        if number in seen:
            continue
        seen.add(number)
        kind = match.group("kind")
        entity_type = "partnership" if kind.startswith("ש") else "nonprofit" if kind.startswith("ע") else "company"
        out.append({"number": number, "type": entity_type, "checksum_valid": is_valid_israeli_id(number)})
    return out


def normalize_case_number(prefix: str, number: str) -> str:
    clean_prefix = re.sub(_Q, '"', prefix).replace("ץ", "צ")
    return f"{clean_prefix} {number.replace('/', '-') if clean_prefix.startswith('ת') else number}".strip()


def extract_case_numbers(text: str) -> list[str]:
    out: list[str] = []
    for match in _CASE_NUMBER.finditer(text or ""):
        normalized = normalize_case_number(match.group("prefix"), match.group("num"))
        if normalized not in out:
            out.append(normalized)
    return out


def extract_nis_amounts(text: str) -> list[float]:
    out: list[float] = []
    for match in _AMOUNT.finditer(text or ""):
        raw = match.group("a1") or match.group("a2")
        try:
            value = float(raw.replace(",", ""))
        except (TypeError, ValueError):
            continue
        # Values below ₪10 are almost always clause/section numbers read next to a currency word.
        if value >= 10 and value not in out:
            out.append(value)
    return out


# ── Rule-based date extraction (fallback when the AI finds none) ─────────
_HE_MONTHS = {
    "ינואר": 1, "פברואר": 2, "מרץ": 3, "מרס": 3, "אפריל": 4, "מאי": 5, "יוני": 6,
    "יולי": 7, "אוגוסט": 8, "ספטמבר": 9, "אוקטובר": 10, "נובמבר": 11, "דצמבר": 12,
}
_EN_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_DATE_KEYWORD = r"(?:ביום|מיום|מתאריך|תאריך|עד\s+ליום|עד\s+יום|dated|on|by|until)"

# Day-first with a 4-digit year, and not embedded in a longer dotted number
# (clause numbering such as 17.2.11.4 is not a date).
_NUM_DATE_4 = re.compile(r"(?<![\d.])(\d{1,2})\s?[./-]\s?(\d{1,2})\s?[./-]\s?((?:19|20)\d{2})(?![\d]|\.\d)")
# A 2-digit year only directly after a date keyword ("ביום 5.3.25"); without one,
# "17.2.11." is a clause number.
_NUM_DATE_2 = re.compile(
    _DATE_KEYWORD + r"\s*:?\s*-?\s*(\d{1,2})[./](\d{1,2})[./](\d{2})(?!\d|\.\d)", re.IGNORECASE
)
_ISO_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})(?!\d)")
_HE_NAMED_DATE = re.compile(
    r"(?<!\d)(\d{1,2})\s+(?:ב|ל)?(" + "|".join(_HE_MONTHS) + r")\s*,?\s+((?:19|20)\d{2})"
)
_EN_DAY_MONTH = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+((?:19|20)\d{2})",
    re.IGNORECASE,
)
_EN_MONTH_DAY = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})",
    re.IGNORECASE,
)


def _iso(year: int, month: int, day: int) -> Optional[str]:
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None


def extract_dates(text: str, limit: int = 20) -> list[str]:
    """Real calendar dates in the text as ISO strings (YYYY-MM-DD), in order of appearance.

    Bare years ("2019"), statute years ("תשכ"ה-1961") and clause numbers ("17.2.11.")
    are excluded on purpose: they are what made the old fallback output look random.
    """
    text = text or ""
    found: dict[str, int] = {}

    def add(pos: int, iso: Optional[str]) -> None:
        if iso and iso not in found:
            found[iso] = pos

    for m in _NUM_DATE_4.finditer(text):
        first, second, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # Day-first (Israeli convention). Only when that is impossible and month-first is
        # not ("01/15/2024"), read it as a US date; 05/03/2025 stays 5 March.
        add(m.start(), _iso(year, second, first) or (_iso(year, first, second) if second > 12 else None))
    for m in _NUM_DATE_2.finditer(text):
        add(m.start(), _iso(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))))
    for m in _ISO_DATE.finditer(text):
        add(m.start(), _iso(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in _HE_NAMED_DATE.finditer(text):
        add(m.start(), _iso(int(m.group(3)), _HE_MONTHS[m.group(2)], int(m.group(1))))
    for m in _EN_DAY_MONTH.finditer(text):
        add(m.start(), _iso(int(m.group(3)), _EN_MONTHS[m.group(2).lower()], int(m.group(1))))
    for m in _EN_MONTH_DAY.finditer(text):
        add(m.start(), _iso(int(m.group(3)), _EN_MONTHS[m.group(1).lower()], int(m.group(2))))
    return sorted(found, key=found.__getitem__)[:limit]


def extract_all(text: str) -> dict:
    return {
        "israeli_ids": extract_israeli_ids(text),
        "companies": extract_company_numbers(text),
        "case_numbers": extract_case_numbers(text),
        "amounts_nis": extract_nis_amounts(text),
    }
