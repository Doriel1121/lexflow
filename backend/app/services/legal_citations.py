"""Detect, normalize and verify Israeli legal citations; retrieve corpus passages.

* ``find_citations(text)`` — statute/regulation titles (e.g. ``חוק החוזים (חלק כללי),
  התשל"ג-1973``) and court case numbers (``ע"א 1234/20``) mentioned in AI output.
* ``verify_citations(db, citations)`` — marks each as verified when it exists in the
  shared ``legal_sources`` corpus. With an empty corpus everything is "unverified",
  which the UI shows as "check before relying" — never as confirmed.
* ``retrieve_law(db, query_vector)`` — nearest statute sections to ground
  legal-reasoning answers in actual text.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.israeli_entities import extract_case_numbers, normalize_case_number

logger = logging.getLogger(__name__)

_Q = "[\"'״׳”’]"
_STATUTE = re.compile(
    rf"(?P<title>(?:חוק|פקודת|תקנות|צו)\s[^\n,;:]{{2,90}}?,\s*(?:ה)?תש[א-ת]{{0,3}}{_Q}?[א-ת]?\s*[-–־]\s*\d{{4}})"
)
_STATUTE_EN = re.compile(r"(?P<title>[A-Z][A-Za-z ()'\-]{3,90}? (?:Law|Ordinance|Regulations), \d{4}-\d{4})")


def normalize_citation(text: str) -> str:
    value = re.sub(_Q, '"', text or "")
    value = re.sub(r"[–־]", "-", value)
    value = re.sub(r"\s*-\s*", "-", value)
    value = re.sub(r"\s+", " ", value).strip().lower()
    return value


def find_citations(text: str) -> list[dict]:
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for pattern in (_STATUTE, _STATUTE_EN):
        for match in pattern.finditer(text or ""):
            title = " ".join(match.group("title").split())
            key = ("statute", normalize_citation(title))
            if key not in seen:
                seen.add(key)
                found.append({"text": title, "kind": "statute", "normalized": key[1]})
    for case_number in extract_case_numbers(text or ""):
        key = ("case", normalize_citation(case_number))
        if key not in seen:
            seen.add(key)
            found.append({"text": case_number, "kind": "case", "normalized": key[1]})
    return found[:20]


async def verify_citations(db: AsyncSession, citations: list[dict]) -> list[dict]:
    if not citations:
        return []
    from app.db.models.legal_source import LegalSource

    normalized = [c["normalized"] for c in citations]
    try:
        rows = await db.execute(
            select(LegalSource.normalized_citation, LegalSource.source_type).where(
                LegalSource.normalized_citation.in_(normalized)
            )
        )
        known = {(t, n) for n, t in rows.all()}
    except Exception as exc:
        logger.warning("citation verification unavailable: %s", type(exc).__name__)
        known = set()

    def is_known(c: dict) -> bool:
        if c["kind"] == "case":
            return ("ruling", c["normalized"]) in known
        return ("statute", c["normalized"]) in known or ("regulation", c["normalized"]) in known

    return [{"text": c["text"], "kind": c["kind"], "verified": is_known(c)} for c in citations]


_CORPUS_SIZE: tuple[float, int] = (0.0, -1)


async def corpus_available(db: AsyncSession) -> bool:
    global _CORPUS_SIZE
    if _CORPUS_SIZE[0] > time.monotonic():
        return _CORPUS_SIZE[1] > 0
    from app.db.models.legal_source import LegalSourceSection

    try:
        count = int((await db.execute(select(func.count(LegalSourceSection.id)).where(LegalSourceSection.embedding.isnot(None)))).scalar() or 0)
    except Exception:
        count = 0
    _CORPUS_SIZE = (time.monotonic() + 300, count)
    return count > 0


async def retrieve_law(db: AsyncSession, query_vector: Optional[list[float]], *, limit: int = 4, max_distance: float = 0.6) -> list[dict]:
    """Nearest statute/ruling sections for a question (empty when no corpus is loaded)."""
    if not query_vector or not await corpus_available(db):
        return []
    from app.db.models.legal_source import LegalSource, LegalSourceSection
    from app.services.vector_search import tune_vector_search

    distance = LegalSourceSection.embedding.cosine_distance(query_vector)
    await tune_vector_search(db)
    rows = await db.execute(
        select(LegalSourceSection.text, LegalSourceSection.section_key, LegalSource.citation, distance.label("distance"))
        .join(LegalSource, LegalSource.id == LegalSourceSection.source_id)
        .where(LegalSourceSection.embedding.isnot(None))
        .order_by(distance)
        .limit(limit)
    )
    return [
        {"text": r.text, "citation": r.citation, "section": r.section_key}
        for r in rows.all()
        if r.distance is not None and r.distance <= max_distance
    ]


__all__ = [
    "find_citations",
    "normalize_citation",
    "normalize_case_number",
    "verify_citations",
    "retrieve_law",
    "corpus_available",
]
