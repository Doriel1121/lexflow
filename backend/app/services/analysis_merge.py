"""Deterministic merge of per-chunk legal analysis partials (map-reduce reduce step)."""
from __future__ import annotations

from typing import Any, Dict, List


def _norm_str(value: Any) -> str:
    return (str(value or "")).strip()


def _party_key(party: Any) -> str:
    if isinstance(party, dict):
        return _norm_str(party.get("name")).lower()
    return _norm_str(party).lower()


def _date_key(item: Any) -> str:
    if isinstance(item, dict):
        return f"{_norm_str(item.get('date'))}|{_norm_str(item.get('description'))}".lower()
    return _norm_str(item).lower()


def _dedupe_list(items: List[Any], key_fn) -> List[Any]:
    seen, out = set(), []
    for item in items or []:
        key = key_fn(item)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _dedupe_strings(items: List[Any]) -> List[str]:
    seen, out = set(), []
    for item in items or []:
        s = _norm_str(item if not isinstance(item, dict) else item.get("name") or item.get("amount"))
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def _pick_document_type(partials: List[Dict[str, Any]]) -> str:
    for partial in partials:
        doc_type = _norm_str(partial.get("document_type"))
        if doc_type and doc_type.lower() not in ("unknown", "unclassified", ""):
            return doc_type
    for partial in partials:
        doc_type = _norm_str(partial.get("document_type"))
        if doc_type:
            return doc_type
    return "Unknown"


def _merge_summaries(partials: List[Dict[str, Any]], filename: str) -> str:
    parts = []
    for partial in partials:
        s = _norm_str(partial.get("summary"))
        if s and s not in parts:
            parts.append(s)
    if not parts:
        return f"Document: {filename} (multi-section analysis)"
    if len(parts) == 1:
        return parts[0]
    return " ".join(parts[:5])[:4000]


def merge_analyses(partials: List[Dict[str, Any]], filename: str = "") -> Dict[str, Any]:
    """
    Merge chunk-level partial JSON analyses into one document-level result.
    """
    valid = [p for p in (partials or []) if isinstance(p, dict)]
    if not valid:
        return {}

    merged: Dict[str, Any] = {
        "document_type": _pick_document_type(valid),
        "document_subtype": "",
        "jurisdiction": "",
        "parties": [],
        "attorneys": [],
        "key_dates": [],
        "financial_terms": [],
        "case_numbers": [],
        "obligations": [],
        "key_clauses": [],
        "risks": [],
        "missing_items": [],
        "related_documents": [],
        "summary": _merge_summaries(valid, filename),
        "tags": [],
        "analysis_mode": "chunked",
        "chunks_analyzed": len(valid),
    }

    for partial in valid:
        if not merged["document_subtype"]:
            merged["document_subtype"] = _norm_str(partial.get("document_subtype"))
        if not merged["jurisdiction"]:
            merged["jurisdiction"] = _norm_str(partial.get("jurisdiction"))

        merged["parties"].extend(partial.get("parties") or [])
        merged["attorneys"].extend(partial.get("attorneys") or [])
        merged["key_dates"].extend(partial.get("key_dates") or [])
        merged["financial_terms"].extend(partial.get("financial_terms") or [])
        merged["case_numbers"].extend(partial.get("case_numbers") or [])
        merged["obligations"].extend(partial.get("obligations") or [])
        merged["key_clauses"].extend(partial.get("key_clauses") or [])
        merged["risks"].extend(partial.get("risks") or [])
        merged["missing_items"].extend(partial.get("missing_items") or [])
        merged["related_documents"].extend(partial.get("related_documents") or [])
        merged["tags"].extend(partial.get("tags") or [])

    merged["parties"] = _dedupe_list(merged["parties"], _party_key)
    merged["attorneys"] = _dedupe_list(
        merged["attorneys"],
        lambda a: _norm_str(a.get("name") if isinstance(a, dict) else a).lower(),
    )
    merged["key_dates"] = _dedupe_list(merged["key_dates"], _date_key)
    merged["financial_terms"] = _dedupe_list(
        merged["financial_terms"],
        lambda f: _norm_str(f.get("amount") if isinstance(f, dict) else f).lower()
        + "|"
        + _norm_str(f.get("description") if isinstance(f, dict) else ""),
    )
    merged["case_numbers"] = _dedupe_strings(merged["case_numbers"])
    merged["obligations"] = _dedupe_list(
        merged["obligations"],
        lambda o: (
            _norm_str(o.get("party") if isinstance(o, dict) else "")
            + "|"
            + _norm_str(o.get("obligation") if isinstance(o, dict) else "")
        ).lower(),
    )
    merged["key_clauses"] = _dedupe_list(
        merged["key_clauses"],
        lambda c: _norm_str(c.get("type") if isinstance(c, dict) else c).lower(),
    )
    merged["risks"] = _dedupe_strings(merged["risks"])
    merged["missing_items"] = _dedupe_strings(merged["missing_items"])
    merged["related_documents"] = _dedupe_strings(merged["related_documents"])
    merged["tags"] = _dedupe_strings(merged["tags"])

    return sanitize_analysis(merged)


# ── Cleaning model output ─────────────────────────────────────────────────
# Models fill unknown values with placeholders ("null", "NaN-NaN-NaN", "2019-00-00"),
# list role labels ("החברה", "הבעלים") as parties, and Hebrew PDFs sometimes store
# numbers right-to-left ("005,2" for 2,500). Shown as-is these look broken.
_EMPTY_VALUES = {"", "null", "none", "nan", "n/a", "na", "unknown", "undefined", "-", "לא ידוע", "לא צוין"}
_ROLE_LABELS = {
    "החברה", "הבעלים", "היזם", "הקבלן", "הדיירים", "בעלי הדירות", "בעלי הזכויות", "יחידי הבעלים",
    "הצדדים", "הצד", "התובע", "התובעת", "התובעים", "הנתבע", "הנתבעת", "הנתבעים", "המבקש", "המבקשת",
    "המשיב", "המשיבה", "המוכר", "הקונה", "המשכיר", "השוכר", "הלקוח", "הנציגות", "המזמין", "הספק",
    "העובד", "המעסיק", "company", "the company", "owner", "owners", "the owners", "developer",
    "the developer", "contractor", "plaintiff", "defendant", "buyer", "seller", "tenant", "landlord",
    "the parties", "party", "client",
}
_HONORIFICS = ('עו"ד', "עוה\"ד", "עו״ד", "מר", "גב'", "גב׳", 'ד"ר', "ד״ר", "adv.", "adv", "mr.", "mrs.", "ms.", "dr.")


def _clean_date(value: Any) -> Any:
    import re

    from app.services.israeli_entities import extract_dates

    text = _norm_str(value)
    if text.lower() in _EMPTY_VALUES or "nan" in text.lower():
        return None
    iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?", text)
    if iso:
        from datetime import datetime

        try:
            return datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).strftime("%Y-%m-%d")
        except ValueError:
            return None  # "2019-00-00": a year without a real day is not a date
    found = extract_dates(text, limit=1)
    return found[0] if found else None


def _is_role_label(name: str) -> bool:
    parts = [p.strip().strip("\"'״׳").lower() for p in name.replace("\\", "/").split("/")]
    return all(p in _ROLE_LABELS for p in parts if p) and any(parts)


def _person_key(name: str) -> str:
    words = name.split()
    while words and words[0].lower() in _HONORIFICS:
        words = words[1:]
    return " ".join(words).lower()


def _clean_amount(value: Any) -> Any:
    import re

    text = _norm_str(value)
    if text.lower() in _EMPTY_VALUES:
        return None
    valid = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
    if "," in text and not valid.fullmatch(text) and valid.fullmatch(text[::-1]):
        return text[::-1]  # right-to-left digits from a Hebrew PDF text layer
    return text


def ground_dates_in_text(result: Dict[str, Any], source_text: str) -> Dict[str, Any]:
    """Keep only key dates that actually appear in the document (in any written date
    format). Models fill blanks: "ביום ____ בחודש ____ 2026" became "2026-01-01 (estimated
    signing date)", and an invented date must never become a suggested deadline.
    Ungrounded entries with a description are kept as obligations instead."""
    if not isinstance(result, dict) or not source_text:
        return result
    from app.services.israeli_entities import extract_dates

    written = set(extract_dates(source_text, limit=1_000_000))
    kept: List[Any] = []
    moved: List[Dict[str, Any]] = []
    for item in result.get("key_dates") or []:
        date = item.get("date") if isinstance(item, dict) else item
        if date in written:
            kept.append(item)
        elif isinstance(item, dict) and _norm_str(item.get("description")):
            moved.append({"party": "", "obligation": _norm_str(item.get("description")), "deadline": None})
    result["key_dates"] = kept
    if moved:
        result["obligations"] = _dedupe_list(
            list(result.get("obligations") or []) + moved,
            lambda o: _norm_str(o.get("obligation") if isinstance(o, dict) else o).lower(),
        )
    return result


def sanitize_analysis(result: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise placeholders and noise in an AI analysis (single-pass or merged)."""
    if not isinstance(result, dict):
        return result

    # Dates lists hold real calendar dates only. Undated milestones ("within 30 days of
    # the permit") are obligations, not dates, so they move there instead of being lost.
    dates = []
    undated: List[Dict[str, Any]] = []
    for item in result.get("key_dates") or []:
        if isinstance(item, dict):
            description = _norm_str(item.get("description"))
            date = _clean_date(item.get("date"))
            if date:
                dates.append({**item, "date": date, "description": description})
            elif description:
                undated.append({"party": "", "obligation": description, "deadline": None})
        elif _clean_date(item):
            dates.append(_clean_date(item))
    result["key_dates"] = _dedupe_list(dates, _date_key)
    if undated:
        result["obligations"] = _dedupe_list(
            list(result.get("obligations") or []) + undated,
            lambda o: _norm_str(o.get("obligation") if isinstance(o, dict) else o).lower(),
        )

    parties: List[Any] = []
    index_by_key: Dict[str, int] = {}
    for party in result.get("parties") or []:
        name = _norm_str(party.get("name") if isinstance(party, dict) else party)
        if not name or name.lower() in _EMPTY_VALUES or _is_role_label(name):
            continue
        key = _person_key(name)
        if key in index_by_key:
            existing = parties[index_by_key[key]]
            existing_name = _norm_str(existing.get("name") if isinstance(existing, dict) else existing)
            if len(name) > len(existing_name):  # keep the more informative form ("עו"ד יוסי אומיד")
                parties[index_by_key[key]] = party
            continue
        index_by_key[key] = len(parties)
        parties.append(party)
    result["parties"] = parties

    terms = []
    for term in result.get("financial_terms") or []:
        if isinstance(term, dict):
            amount = _clean_amount(term.get("amount"))
            description = _norm_str(term.get("description"))
            if amount and not any(ch.isdigit() for ch in amount):
                # "סכום הערבות" is a description of an (unstated) amount, not an amount.
                description = f"{amount} — {description}" if description and amount not in description else (description or amount)
                amount = None
            if not amount and not description:
                continue
            terms.append({**term, "amount": amount, "description": description})
        elif _clean_amount(term):
            terms.append(_clean_amount(term))
    result["financial_terms"] = terms
    return result
