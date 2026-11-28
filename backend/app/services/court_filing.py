"""Court Filing Copilot — exhibits, the pre-filing checklist and the filing record.

The lawyer uploads to נט המשפט themselves (no public API; login is by smart card).
LexFlow prepares the package, checks it before upload, and records the filing: the
deadline it satisfies is closed, the case gets an event and the package is kept in the
case's documents.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.legal_workflow_constants import CourtBundleStatus, LegalDraftStatus, WorkflowStatus
from app.db.models.deadline import Deadline, DeadlineStatus
from app.db.models.document import Document, DocumentProcessingStatus
from app.db.models.legal_workflow import CourtBundle, LegalDraft, LegalWorkflow
from app.services.legal_drafting import extract_exhibit_references

_HE_PREFIX = re.compile(r"^(?:ו|ה|ב|ל|מ|ש|כ){1,2}(?=[א-ת]{3,})")
_STOP = {"של", "את", "על", "עם", "מיום", "ביום", "העתק", "מצב", "ומסומן", "נספח", "הנ\"ל", "לעיל"}


def _tokens(text: str) -> set:
    words = re.findall(r"[א-ת\"״']{2,}|[A-Za-z]{3,}|\d{2,}", (text or "").lower())
    out = set()
    for word in words:
        word = word.strip("\"״'")
        if word in _STOP or len(word) < 2:
            continue
        out.add(_HE_PREFIX.sub("", word) if len(word) >= 5 else word)
    return out


def _similar(a: str, b: str) -> bool:
    """Same word, or the same Hebrew stem in another form (construct state and plural change
    the ending: החלטת / החלטה, מכתבי / מכתב)."""
    if a == b:
        return True
    return len(a) >= 4 and len(b) >= 4 and a[:3] == b[:3] and not a.isdigit()


# ── Exhibits ──────────────────────────────────────────────────────────────
async def case_documents(db: AsyncSession, workflow: LegalWorkflow) -> List[Document]:
    """Documents that may become exhibits: the case's documents (and the source document)."""
    conditions = [Document.case_id == workflow.case_id]
    if workflow.source_document_id:
        conditions.append(Document.id == workflow.source_document_id)
    rows = await db.execute(
        select(Document)
        .where(Document.organization_id == workflow.organization_id, or_(*conditions))
        .where(or_(Document.ingestion_method.is_(None), Document.ingestion_method != "court_filing"))
        .order_by(Document.created_at.asc())
    )
    return list(rows.scalars().all())


def suggest_exhibits(references: List[Dict[str, Any]], documents: List[Document]) -> List[Dict[str, Any]]:
    """Match each "נספח N" the draft cites to the case document that best fits its description
    (words shared with the file name, classification and opening text). Unmatched references
    are still returned so the lawyer sees what is missing."""
    profiles = [
        (doc, _tokens(" ".join(filter(None, [doc.filename, doc.classification, (doc.content or "")[:600]]))))
        for doc in documents
    ]
    used: set = set()
    suggestions = []
    for ref in references:
        wanted = _tokens(ref.get("description") or "")
        best, best_score = None, 0
        for doc, profile in profiles:
            if doc.id in used:
                continue
            score = sum(1 for word in wanted if any(_similar(word, other) for other in profile))
            if score > best_score:
                best, best_score = doc, score
        if best is not None:
            used.add(best.id)
        suggestions.append({
            "number": ref["number"],
            "description": ref.get("description") or "",
            "document_id": best.id if best is not None else None,
            "filename": best.filename if best is not None else None,
            "score": best_score,
        })
    return suggestions


def exhibit_label(doc: Document, description: str = "") -> str:
    return (description or "").strip() or os.path.splitext(doc.filename or "")[0]


# ── Checklist ─────────────────────────────────────────────────────────────
def _item(key: str, status: str, **params: Any) -> Dict[str, Any]:
    return {"key": key, "status": status, "params": params}


async def latest_bundle(db: AsyncSession, workflow_id: int) -> Optional[CourtBundle]:
    return (
        await db.execute(
            select(CourtBundle).where(CourtBundle.workflow_id == workflow_id).order_by(CourtBundle.created_at.desc()).limit(1)
        )
    ).scalars().first()


async def approved_draft(db: AsyncSession, workflow: LegalWorkflow) -> Optional[LegalDraft]:
    if not workflow.active_draft_id:
        return None
    draft = await db.get(LegalDraft, workflow.active_draft_id)
    return draft if draft and draft.status == LegalDraftStatus.APPROVED.value else None


async def open_deadlines(db: AsyncSession, workflow: LegalWorkflow) -> List[Deadline]:
    """Deadlines this filing may satisfy: open ones on the source document, else the case."""
    scope = (
        Deadline.document_id == workflow.source_document_id
        if workflow.source_document_id
        else Deadline.case_id == workflow.case_id
    )
    rows = await db.execute(
        select(Deadline)
        .where(
            Deadline.organization_id == workflow.organization_id,
            scope,
            Deadline.status.in_([DeadlineStatus.SUGGESTED.value, DeadlineStatus.CONFIRMED.value]),
            Deadline.is_completed.is_(False),
        )
        .order_by(Deadline.deadline_date.asc())
    )
    return list(rows.scalars().all())


async def build_checklist(db: AsyncSession, workflow: LegalWorkflow) -> Dict[str, Any]:
    """What to check before uploading to נט המשפט. `ready` is false while any item is an error."""
    from app.core.timeutil import days_until

    items: List[Dict[str, Any]] = []
    meta = workflow.metadata_json or {}
    draft = await approved_draft(db, workflow)
    items.append(_item("draft_approved", "ok" if draft else "error"))

    text = (draft.content_text if draft else "") or ""
    exhibits = meta.get("exhibits") or []
    cited = sorted({r["number"] for r in extract_exhibit_references(text)})
    missing = [n for n in cited if n > len(exhibits)]
    uncited = [n for n in range(1, len(exhibits) + 1) if n not in cited]
    status = "error" if missing else ("warning" if uncited else "ok")
    items.append(_item("exhibit_references", status, cited=cited, attached=len(exhibits), missing=missing, uncited=uncited))

    bundle = await latest_bundle(db, workflow.id)
    manifest = (bundle.manifest or {}) if bundle else {}
    ready_bundle = bool(bundle and bundle.status == CourtBundleStatus.READY.value)
    items.append(_item("package_assembled", "ok" if ready_bundle else "error",
                       error=((bundle.error or {}).get("detail") if bundle else None)))
    if ready_bundle:
        assembled_at = manifest.get("assembled_at") or ""
        changed_after = max(filter(None, [meta.get("exhibits_updated_at"),
                                          draft.approved_at.isoformat() if draft and draft.approved_at else None]),
                            default="")
        if assembled_at and changed_after and changed_after > assembled_at:
            items.append(_item("package_outdated", "error"))

        cap = int(manifest.get("max_volume_bytes") or 0)
        volumes = manifest.get("volumes") or []
        largest = max((v.get("size_bytes") or 0 for v in volumes), default=0)
        items.append(_item(
            "file_sizes", "ok" if not cap or largest <= cap else "error",
            volumes=len(volumes), largest_mb=round(largest / 1048576, 1), max_mb=round(cap / 1048576),
        ))
        scanned = [e["number"] for e in manifest.get("exhibits") or [] if (e.get("flags") or {}).get("scanned")]
        if scanned:
            items.append(_item("scanned_exhibits", "warning", exhibits=scanned))
        converted = [e["number"] for e in manifest.get("exhibits") or [] if (e.get("flags") or {}).get("converted") == "word"]
        if converted:
            items.append(_item("converted_exhibits", "warning", exhibits=converted))

    tail = text[-400:]
    items.append(_item("signature_block", "ok" if re.search(r"עו[\"״]ד|ב[\"״]כ", tail) else "warning"))
    case_number = meta.get("case_number") or ""
    if case_number:
        compact = lambda s: re.sub(r"[\s\"״']", "", s)  # noqa: E731
        items.append(_item("case_number", "ok" if compact(case_number) in compact(text) else "warning",
                           case_number=case_number))

    deadlines = await open_deadlines(db, workflow)
    if deadlines:
        nearest = deadlines[0]
        days = days_until(nearest.deadline_date)
        status = "error" if days < 0 else ("warning" if days <= 3 else "ok")
        items.append(_item("deadline", status, days=days, date=nearest.deadline_date.date().isoformat(),
                           description=nearest.description or ""))
    else:
        items.append(_item("deadline", "info", days=None))

    return {"items": items, "ready": not any(i["status"] == "error" for i in items)}


# ── Filing record ─────────────────────────────────────────────────────────
async def save_package_to_case(db: AsyncSession, workflow: LegalWorkflow, bundle: CourtBundle,
                               draft: Optional[LegalDraft], user_id: int) -> Optional[Document]:
    """Keep the filed package in the case's documents (searchable, part of the record)."""
    import hashlib

    from app.db.models.legal_workflow import LegalArtifact
    from app.services.court_bundle_assembler import package_base_name
    from app.services.storage import cleanup_temp_path, storage_service

    artifact = await db.get(LegalArtifact, bundle.final_artifact_id) if bundle.final_artifact_id else None
    key = storage_service.key_from_reference(artifact.storage_url) if artifact else None
    if not key:
        return None
    local = None
    try:
        local = await storage_service.download_to_temp(key)
        with open(local, "rb") as fh:
            data = fh.read()
    finally:
        cleanup_temp_path(local)
    filename = f"{package_base_name(workflow)} (הוגש).pdf"
    stored = await storage_service.store_bytes(
        data, organization_id=workflow.organization_id, filename="filed_package.pdf", category="filings"
    )
    doc = Document(
        filename=filename,
        s3_url=storage_service.reference_for(stored.key),
        storage_key=stored.key,
        uploaded_by_user_id=user_id,
        organization_id=workflow.organization_id,
        case_id=workflow.case_id,
        classification=(bundle.manifest or {}).get("title") or "הגשה לבית המשפט",
        content=(draft.content_text if draft else None),
        language="he",
        page_count=(bundle.manifest or {}).get("total_pages") or 0,
        processing_status=DocumentProcessingStatus.COMPLETED,
        processing_stage="completed",
        processing_progress=100.0,
        ingestion_method="court_filing",
        content_sha256=hashlib.sha256(data).hexdigest(),
        file_size_bytes=len(data),
    )
    db.add(doc)
    await db.flush()
    return doc


async def mark_filed(
    db: AsyncSession,
    workflow: LegalWorkflow,
    *,
    user_id: int,
    filed_at: Optional[datetime],
    reference: str,
    notes: str,
    deadline_ids: List[int],
) -> Dict[str, Any]:
    """Record that the package was filed in נט המשפט and close what it satisfied."""
    from app.db.models.case_event import CaseEvent
    from app.services.audit import log_audit
    from app.services.workflow_engine import workflow_engine

    if workflow.status != WorkflowStatus.READY_FOR_COURT_SUBMISSION.value:
        raise ValueError(f"Only a ready package can be marked as filed (status: {workflow.status})")
    bundle = await latest_bundle(db, workflow.id)
    if not bundle or bundle.status != CourtBundleStatus.READY.value:
        raise ValueError("The package is not assembled")

    when = (filed_at or datetime.utcnow()).replace(tzinfo=None)
    closed: List[int] = []
    if deadline_ids:
        rows = await db.execute(
            select(Deadline).where(
                Deadline.id.in_(deadline_ids),
                Deadline.organization_id == workflow.organization_id,
                Deadline.status != DeadlineStatus.DISMISSED.value,
            )
        )
        for deadline in rows.scalars().all():
            # Met: no more alerts, counted as done in analytics, kept on the case.
            deadline.status = DeadlineStatus.CONFIRMED.value
            deadline.is_completed = True
            deadline.completed_at = deadline.completed_at or datetime.utcnow()
            deadline.confirmed_by_id = deadline.confirmed_by_id or user_id
            deadline.confirmed_at = deadline.confirmed_at or datetime.utcnow()
            closed.append(deadline.id)

    draft = await approved_draft(db, workflow)
    filed_doc = await save_package_to_case(db, workflow, bundle, draft, user_id)

    title = (bundle.manifest or {}).get("title") or "מסמך"
    filing = {
        "filed_at": when.isoformat(),
        "reference": (reference or "").strip()[:64],
        "notes": (notes or "").strip()[:1000],
        "filed_by_user_id": user_id,
        "deadline_ids": closed,
        "document_id": filed_doc.id if filed_doc else None,
        "bundle_id": bundle.id,
    }
    meta = dict(workflow.metadata_json or {})
    meta["filing"] = filing
    workflow.metadata_json = meta
    workflow.completed_at = datetime.utcnow()

    description = f"{title} הוגש בנט המשפט"
    if filing["reference"]:
        description += f" (אסמכתא {filing['reference']})"
    db.add(CaseEvent(
        case_id=workflow.case_id, organization_id=workflow.organization_id, user_id=user_id,
        event_type="court_filing", description=description,
        metadata_json={"workflow_id": workflow.id, **filing},
    ))
    await workflow_engine.transition_workflow(
        db, workflow, WorkflowStatus.SUBMITTED.value, actor_user_id=user_id,
        event_type="workflow.submitted", payload=filing,
    )
    await db.commit()
    try:
        await log_audit(
            db, event_type="court_filing_recorded", organization_id=workflow.organization_id, user_id=user_id,
            resource_type="legal_workflow", resource_id=str(workflow.id),
            metadata_json={"reference": filing["reference"], "deadlines_closed": closed},
        )
    except Exception:
        pass
    await workflow_engine.publish_workflow_update(db, workflow.id, workflow.organization_id, description)
    return filing
