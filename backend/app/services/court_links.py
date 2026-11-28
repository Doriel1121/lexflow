"""Court case numbers ↔ LexFlow cases.

Every court document carries its case number (ת"א 34567-08-26). Once a number is linked
to a LexFlow case — by the lawyer, by "Prepare response", or by the Connector — every
later document, decision or hearing with that number routes to the case automatically.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.court_connector import CourtCaseLink
from app.services.israeli_entities import extract_case_numbers


def normalize_number(raw: str) -> str:
    """Canonical form: the court prefix with ASCII quotes, then the number."""
    found = extract_case_numbers(raw or "")
    if found:
        return found[0][:64]
    return re.sub(r"\s+", " ", (raw or "").replace("״", '"')).strip()[:64]


def numbers_in(text: str) -> List[str]:
    return [n[:64] for n in extract_case_numbers(text or "")]


_CORE = re.compile(r"\d+(?:[-/]\d+)+")


def _split(number: str) -> tuple[str, str]:
    """(prefix, core): 'ת"א 34567-08-26' → ('ת"א', '34567-08-26')."""
    cores = _CORE.findall(number or "")
    if not cores:
        return "", ""
    core = cores[-1]
    return number[: number.rfind(core)].strip(), core


async def get_link(db: AsyncSession, organization_id: int, number: str) -> Optional[CourtCaseLink]:
    normalized = normalize_number(number)
    exact = (
        await db.execute(
            select(CourtCaseLink).where(
                CourtCaseLink.organization_id == organization_id,
                CourtCaseLink.case_number == normalized,
            )
        )
    ).scalars().first()
    if exact:
        return exact
    # The same case is often written with and without its prefix (AI metadata, the court
    # site's lists). Match on the number when one side has no prefix and only one link fits;
    # two different explicit prefixes are different proceedings and never match.
    prefix, core = _split(normalized)
    if not core:
        return None
    candidates = [
        link
        for link in (
            await db.execute(
                select(CourtCaseLink).where(
                    CourtCaseLink.organization_id == organization_id,
                    CourtCaseLink.case_number.like(f"%{core}"),
                )
            )
        ).scalars().all()
        if _split(link.case_number)[1] == core and not (prefix and _split(link.case_number)[0])
    ]
    return candidates[0] if len(candidates) == 1 else None


async def upsert_link(
    db: AsyncSession,
    organization_id: int,
    number: str,
    *,
    case_id: Optional[int] = None,
    court: Optional[str] = None,
    title: Optional[str] = None,
    source: str = "manual",
    details: Optional[dict] = None,
    synced: bool = False,
) -> CourtCaseLink:
    """Create or update the link. An existing case link is never moved to another case
    silently: only an empty one is filled."""
    normalized = normalize_number(number)
    link = await get_link(db, organization_id, number)
    if link is None:
        link = CourtCaseLink(organization_id=organization_id, case_number=normalized, source=source)
        db.add(link)
    elif _split(normalized)[0] and not _split(link.case_number)[0]:
        link.case_number = normalized  # keep the full court form once it is known
    if case_id and not link.case_id:
        link.case_id = case_id
    if court:
        link.court = court[:160]
    if title:
        link.title = title[:300]
    if details is not None:
        link.details = details
    if synced:
        link.last_synced_at = datetime.utcnow()
    await db.flush()
    return link


async def link_numbers_to_case(db: AsyncSession, organization_id: int, case_id: int, numbers: Iterable[str],
                               source: str = "document") -> None:
    for number in numbers:
        if number:
            await upsert_link(db, organization_id, number, case_id=case_id, source=source)


async def case_for_numbers(db: AsyncSession, organization_id: int, numbers: Iterable[str]) -> Optional[int]:
    """The LexFlow case linked to any of these court numbers, if one is."""
    for number in numbers:
        link = await get_link(db, organization_id, number)
        if link and link.case_id:
            return link.case_id
    return None
