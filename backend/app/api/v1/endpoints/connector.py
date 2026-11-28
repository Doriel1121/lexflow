"""LexFlow Connector for נט המשפט.

Net HaMishpat has no public API and its login is personal (national identification with
an SMS code, or a smart card), so LexFlow never logs in on a lawyer's behalf. The
Connector browser extension works inside the lawyer's own session and talks to these
endpoints with a revocable token obtained by pairing:

  lawyer (logged in to LexFlow)  →  POST /connector/netlaw/pairing-code  → one-time code
  extension                      →  POST /connector/netlaw/pair          → device token (shown once)
  extension                      →  GET  /connector/netlaw/adapter       → versioned site adapter
  extension                      →  POST /connector/netlaw/sync          → cases, hearings, documents seen
  extension                      →  POST /connector/netlaw/documents     → a court document downloaded
  extension                      →  GET  /connector/netlaw/filings/pending, POST …/confirm
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import RoleChecker, get_current_org, get_db
from app.db.models.court_connector import ConnectorToken, CourtCaseLink, CourtDocument
from app.db.models.user import User, UserRole
from app.services import court_links

logger = logging.getLogger(__name__)

user_router = APIRouter(prefix="/connector/netlaw", tags=["connector"])
device_router = APIRouter(prefix="/connector/netlaw", tags=["connector"])

PAIRING_TTL = timedelta(minutes=10)
_ADAPTER_PATH = Path(__file__).resolve().parents[3] / "connectors" / "netlaw_adapter.json"
_MAX_DOCUMENT_BYTES = 40 * 1024 * 1024


def _hash(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _ensure_enabled() -> None:
    if not settings.NETLAW_CONNECTOR_ENABLED:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The Connector is switched off")


# ── Lawyer-facing (normal LexFlow login) ──────────────────────────────────
class CaseLinkUpdate(BaseModel):
    case_id: Optional[int] = None


@user_router.post("/pairing-code")
async def create_pairing_code(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: Optional[int] = Depends(get_current_org),
):
    """A one-time code the lawyer types into the extension (valid 10 minutes)."""
    _ensure_enabled()
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))  # e.g. 3F9A-0C21-7B44
    row = ConnectorToken(
        organization_id=org_id, user_id=current_user.id, pairing_code_hash=_hash(code),
        pairing_expires_at=datetime.utcnow() + PAIRING_TTL,
    )
    db.add(row)
    await db.commit()
    return {"code": code, "expires_at": row.pairing_expires_at}


@user_router.get("/status")
async def connector_status(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RoleChecker(list(UserRole))),
    org_id: Optional[int] = Depends(get_current_org),
):
    """Paired devices, the adapter version, and court cases not yet linked to a LexFlow case."""
    tokens = (
        await db.execute(
            select(ConnectorToken)
            .where(ConnectorToken.organization_id == org_id, ConnectorToken.token_hash.isnot(None))
            .order_by(ConnectorToken.paired_at.desc())
        )
    ).scalars().all()
    links = (
        await db.execute(
            select(CourtCaseLink).where(CourtCaseLink.organization_id == org_id).order_by(CourtCaseLink.case_number)
        )
    ).scalars().all()
    adapter = _load_adapter()

    # For a court case nobody linked yet, the likeliest LexFlow case (by parties and title),
    # so linking is one click instead of a search through every case.
    from app.services.case_suggestion import case_suggestion_service

    suggestions: Dict[int, Any] = {}
    for link in links:
        if link.case_id:
            continue
        hint = " ".join(filter(None, [link.title, " ".join(
            str(p.get("name", "")) for p in ((link.details or {}).get("parties") or []) if isinstance(p, dict)
        )]))
        suggestion = await case_suggestion_service.suggest_case(db, search_text=hint, org_id=org_id) if hint else None
        if suggestion:
            suggestions[link.id] = {"case_id": suggestion.case_id, "title": suggestion.case_title,
                                    "confidence": suggestion.confidence}
    return {
        "enabled": settings.NETLAW_CONNECTOR_ENABLED,
        "adapter": {"version": adapter.get("version"), "verified": bool(adapter.get("verified"))},
        "devices": [
            {
                "id": t.id, "device_label": t.device_label, "paired_at": t.paired_at, "last_used_at": t.last_used_at,
                "revoked": t.revoked_at is not None, "mine": t.user_id == current_user.id,
            }
            for t in tokens
        ],
        "court_cases": [
            {
                "id": link.id, "case_number": link.case_number, "court": link.court, "title": link.title,
                "case_id": link.case_id, "source": link.source, "last_synced_at": link.last_synced_at,
                "suggested_case": suggestions.get(link.id),
            }
            for link in links
        ],
    }


@user_router.delete("/devices/{token_id}")
async def revoke_device(
    token_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: Optional[int] = Depends(get_current_org),
):
    token = await db.get(ConnectorToken, token_id)
    if not token or token.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Device not found")
    if token.user_id != current_user.id and current_user.role not in (UserRole.ADMIN, UserRole.ORG_ADMIN):
        raise HTTPException(status_code=403, detail="Only the device owner or a firm admin can revoke it")
    token.revoked_at = datetime.utcnow()
    await db.commit()
    return {"status": "revoked"}


@user_router.put("/court-cases/{link_id}")
async def link_court_case(
    link_id: int,
    body: CaseLinkUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: Optional[int] = Depends(get_current_org),
):
    """Link (or unlink) a court case number to a LexFlow case."""
    from app.db.models.case import Case

    link = await db.get(CourtCaseLink, link_id)
    if not link or link.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Court case not found")
    if body.case_id is not None:
        case = await db.get(Case, body.case_id)
        if not case or case.organization_id != org_id:
            raise HTTPException(status_code=404, detail="Case not found")
    link.case_id = body.case_id
    await db.commit()
    return {"id": link.id, "case_number": link.case_number, "case_id": link.case_id}


# ── Extension-facing (Connector token) ────────────────────────────────────
class PairRequest(BaseModel):
    code: str
    device_label: Optional[str] = None


async def connector_device(
    x_lexflow_connector: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> ConnectorToken:
    """Authenticate the extension by its token and bind the firm's tenant context."""
    _ensure_enabled()
    if not x_lexflow_connector:
        raise HTTPException(status_code=401, detail="Connector token required")
    token = (
        await db.execute(select(ConnectorToken).where(ConnectorToken.token_hash == _hash(x_lexflow_connector)))
    ).scalars().first()
    if not token or token.revoked_at is not None:
        raise HTTPException(status_code=401, detail="Connector token is invalid or revoked")
    from app.db.models.user import User as DBUser
    from app.db.session import bind_tenant

    owner = await db.get(DBUser, token.user_id)
    if not owner or not owner.is_active or owner.organization_id != token.organization_id:
        raise HTTPException(status_code=401, detail="The paired user no longer has access")
    token.last_used_at = datetime.utcnow()
    await db.commit()
    await bind_tenant(db, token.organization_id)
    return token


@device_router.post("/pair")
async def pair_device(body: PairRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Exchange a one-time code for a device token. The token is returned once."""
    from app.core.rate_limit import enforce_rate_limit

    _ensure_enabled()
    client_ip = request.client.host if request.client else "unknown"
    await enforce_rate_limit("connector-pair", client_ip, limit=10, window_seconds=60)
    code = (body.code or "").strip().upper()
    row = (
        await db.execute(select(ConnectorToken).where(ConnectorToken.pairing_code_hash == _hash(code)))
    ).scalars().first()
    if not row or row.token_hash or not row.pairing_expires_at or row.pairing_expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="The code is invalid or expired — create a new one in LexFlow")
    token = "lxc_" + secrets.token_urlsafe(32)
    row.token_hash = _hash(token)
    row.pairing_code_hash = None
    row.paired_at = datetime.utcnow()
    row.device_label = (body.device_label or "Connector")[:120]
    await db.commit()
    return {"token": token, "organization_id": row.organization_id, "user_id": row.user_id}


def _load_adapter() -> Dict[str, Any]:
    path = Path(settings.NETLAW_ADAPTER_PATH) if settings.NETLAW_ADAPTER_PATH else _ADAPTER_PATH
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"adapter": "netlaw", "version": "0", "verified": False, "pages": {}}


@device_router.get("/adapter")
async def get_adapter(token: ConnectorToken = Depends(connector_device)):
    """The current site adapter. Unverified adapters run capture mode only."""
    return _load_adapter()


class HearingIn(BaseModel):
    date: str  # ISO date as shown in the court system
    time: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None


class CourtDocumentIn(BaseModel):
    external_id: str = Field(..., max_length=200)
    title: Optional[str] = Field(default=None, max_length=300)
    kind: Optional[str] = Field(default=None, max_length=60)
    filed_at: Optional[str] = None


class CourtCaseIn(BaseModel):
    case_number: str = Field(..., max_length=80)
    court: Optional[str] = None
    title: Optional[str] = None
    status: Optional[str] = None
    judge: Optional[str] = None
    parties: List[Dict[str, Any]] = []
    hearings: List[HearingIn] = []
    documents: List[CourtDocumentIn] = []


class SyncRequest(BaseModel):
    adapter_version: Optional[str] = None
    cases: List[CourtCaseIn] = Field(default_factory=list, max_length=500)


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    from app.services.israeli_entities import parse_legal_date

    parsed = parse_legal_date(value) if value else None
    return parsed.replace(tzinfo=None) if parsed else None


@device_router.post("/sync")
async def sync_cases(body: SyncRequest, token: ConnectorToken = Depends(connector_device), db: AsyncSession = Depends(get_db)):
    """What the lawyer's Net HaMishpat session shows: cases, hearings and documents. Links
    cases by number, adds hearings as confirmed court deadlines, and lists the documents
    LexFlow does not have yet (the extension then downloads and uploads them)."""
    from app.db.models.deadline import Deadline, DeadlineSource, DeadlineStatus, DeadlineType

    org_id = token.organization_id
    linked, unlinked, needed = [], [], []
    hearings_added = 0
    for case in body.cases:
        details = {"status": case.status, "judge": case.judge, "parties": case.parties[:20]}
        link = await court_links.upsert_link(
            db, org_id, case.case_number, court=case.court, title=case.title, source="connector",
            details=details, synced=True,
        )
        (linked if link.case_id else unlinked).append(link.case_number)

        for hearing in case.hearings[:50]:
            when = _parse_dt(f"{hearing.date} {hearing.time or ''}".strip()) or _parse_dt(hearing.date)
            if not when or not link.case_id:
                continue
            existing = (
                await db.execute(
                    select(Deadline).where(
                        Deadline.organization_id == org_id, Deadline.case_id == link.case_id,
                        Deadline.deadline_type == DeadlineType.HEARING,
                        Deadline.source == DeadlineSource.COURT.value,
                        Deadline.deadline_date == when,
                    )
                )
            ).scalars().first()
            if existing:
                continue
            db.add(Deadline(
                case_id=link.case_id, organization_id=org_id, deadline_date=when, deadline_type=DeadlineType.HEARING,
                description=" · ".join(filter(None, [hearing.description or "דיון", hearing.location])),
                confidence_score=1.0, status=DeadlineStatus.CONFIRMED.value, source=DeadlineSource.COURT.value,
                title=f"דיון — {link.case_number}",
            ))
            hearings_added += 1

        for doc in case.documents[:200]:
            row = (
                await db.execute(
                    select(CourtDocument).where(CourtDocument.organization_id == org_id,
                                                CourtDocument.external_id == doc.external_id)
                )
            ).scalars().first()
            if row is None:
                row = CourtDocument(organization_id=org_id, case_number=link.case_number, external_id=doc.external_id,
                                    title=doc.title, kind=doc.kind, filed_at=_parse_dt(doc.filed_at))
                db.add(row)
            if row.document_id is None:
                needed.append({"external_id": doc.external_id, "case_number": link.case_number})
    await db.commit()
    logger.info("connector sync org=%s cases=%s needed=%s adapter=%s", org_id, len(body.cases), len(needed),
                body.adapter_version)
    return {"cases": len(body.cases), "linked": linked, "unlinked": unlinked, "hearings_added": hearings_added,
            "documents_needed": needed}


@device_router.post("/documents")
async def upload_court_document(
    file: UploadFile = File(...),
    external_id: str = Form(...),
    case_number: str = Form(...),
    title: Optional[str] = Form(default=None),
    kind: Optional[str] = Form(default=None),
    filed_at: Optional[str] = Form(default=None),
    token: ConnectorToken = Depends(connector_device),
    db: AsyncSession = Depends(get_db),
):
    """A court document the extension downloaded through the lawyer's session. It goes
    through the normal pipeline and appears in Intake, routed to the case by number."""
    import io
    import os

    from app.crud.document import document_crud
    from app.schemas.document import DocumentCreate
    from app.services import document_queue
    from app.services.malware_scan import scan_fileobj
    from app.services.storage import ALLOWED_EXTENSIONS, display_filename, sniff_matches_extension, storage_service

    org_id = token.organization_id
    row = (
        await db.execute(select(CourtDocument).where(CourtDocument.organization_id == org_id,
                                                     CourtDocument.external_id == external_id))
    ).scalars().first()
    if row and row.document_id:
        return {"status": "duplicate", "document_id": row.document_id}

    filename = display_filename(file.filename, default="court_document.pdf")[:200]
    ext = os.path.splitext(filename)[1].lower()
    data = await file.read(_MAX_DOCUMENT_BYTES + 1)
    if len(data) > _MAX_DOCUMENT_BYTES:
        raise HTTPException(status_code=413, detail="File too large")
    if ext not in ALLOWED_EXTENSIONS or not sniff_matches_extension(data[:8192], ext):
        raise HTTPException(status_code=415, detail="Unsupported or mismatched file type")
    await scan_fileobj(io.BytesIO(data))

    link = await court_links.upsert_link(db, org_id, case_number, source="connector")
    stored = await storage_service.store_bytes(data, organization_id=org_id, filename=filename, category="court")
    document = await document_crud.create(
        db,
        DocumentCreate(filename=filename, s3_url=storage_service.reference_for(stored.key), case_id=link.case_id,
                       content=None, classification="Pending Analysis", language=None, page_count=0),
        uploaded_by_user_id=token.user_id, organization_id=org_id, storage_key=stored.key,
        content_sha256=hashlib.sha256(data).hexdigest(), file_size_bytes=stored.size, commit=False,
    )
    document.ingestion_method = "netlaw_sync"
    document.email_from = "נט המשפט"
    parts: list = []
    for part in (title, kind, link.case_number):
        if part and not any(part in kept for kept in parts):
            parts.append(part)
    document.email_subject = " · ".join(parts)[:500]
    document.email_received_at = _parse_dt(filed_at) or datetime.utcnow()
    run_id = document_queue.prepare_run(document)
    db.add(document)
    await db.flush()
    if row is None:
        row = CourtDocument(organization_id=org_id, case_number=link.case_number, external_id=external_id,
                            title=title, kind=kind, filed_at=_parse_dt(filed_at))
        db.add(row)
    row.document_id = document.id
    await db.commit()
    document_queue.dispatch(document.id, file_ref=stored.key, user_id=token.user_id, organization_id=org_id,
                            run_id=run_id)
    return {"status": "ok", "document_id": document.id, "case_id": link.case_id}


@device_router.get("/filings/pending")
async def pending_filings(
    case_number: Optional[str] = None,
    token: ConnectorToken = Depends(connector_device),
    db: AsyncSession = Depends(get_db),
):
    """Packages ready to file, for the filing screen the lawyer is on (by case number)."""
    from app.core.legal_workflow_constants import WorkflowStatus
    from app.db.models.legal_workflow import CourtBundleItem, LegalArtifact, LegalWorkflow
    from app.services.court_filing import latest_bundle
    from app.services.storage import storage_service

    org_id = token.organization_id
    query = select(LegalWorkflow).where(
        LegalWorkflow.organization_id == org_id,
        LegalWorkflow.status == WorkflowStatus.READY_FOR_COURT_SUBMISSION.value,
    )
    if case_number:
        link = await court_links.get_link(db, org_id, case_number)
        if not link or not link.case_id:
            return {"filings": []}
        query = query.where(LegalWorkflow.case_id == link.case_id)
    filings = []
    for workflow in (await db.execute(query.order_by(LegalWorkflow.updated_at.desc()).limit(20))).scalars().all():
        bundle = await latest_bundle(db, workflow.id)
        if not bundle:
            continue
        items = (
            await db.execute(select(CourtBundleItem).where(CourtBundleItem.bundle_id == bundle.id)
                             .order_by(CourtBundleItem.sort_order))
        ).scalars().all()
        volumes = []
        for item in items:
            artifact = await db.get(LegalArtifact, item.artifact_id) if item.artifact_id else None
            key = storage_service.key_from_reference(artifact.storage_url) if artifact else None
            url = await storage_service.presigned_url(key, filename=artifact.filename, disposition="attachment",
                                                      ttl=300) if key else None
            volumes.append({"item_id": item.id, "filename": artifact.filename if artifact else item.label,
                            "size_bytes": artifact.size_bytes if artifact else None, "download_url": url})
        manifest = bundle.manifest or {}
        filings.append({
            "workflow_id": workflow.id, "title": manifest.get("title"), "case_number": manifest.get("case_number"),
            "pages": manifest.get("total_pages"), "volumes": volumes,
        })
    return {"filings": filings}


class FilingConfirmation(BaseModel):
    reference: Optional[str] = None
    filed_at: Optional[str] = None


@device_router.post("/filings/{workflow_id}/confirm")
async def confirm_filing(
    workflow_id: int,
    body: FilingConfirmation,
    token: ConnectorToken = Depends(connector_device),
    db: AsyncSession = Depends(get_db),
):
    """The lawyer clicked submit in Net HaMishpat; the extension read the confirmation."""
    from app.crud.legal_workflow import legal_workflow_crud
    from app.services import court_filing

    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, token.organization_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Filing not found")
    checklist = await court_filing.build_checklist(db, workflow)
    if not checklist["ready"]:
        raise HTTPException(status_code=409, detail={"code": "checklist_errors",
                                                     "items": [i for i in checklist["items"] if i["status"] == "error"]})
    try:
        filing = await court_filing.mark_filed(
            db, workflow, user_id=token.user_id, filed_at=_parse_dt(body.filed_at), reference=body.reference or "",
            notes="נקלט אוטומטית מנט המשפט (Connector)",
            deadline_ids=list((workflow.metadata_json or {}).get("planned_deadline_ids") or []),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "filed", "filing": filing}


class TelemetryEvent(BaseModel):
    adapter_version: Optional[str] = None
    page_type: str
    ok: bool
    error: Optional[str] = Field(default=None, max_length=300)


@device_router.post("/telemetry")
async def connector_telemetry(events: List[TelemetryEvent], token: ConnectorToken = Depends(connector_device)):
    """Adapter health: parse failures per page type drive the kill switch and adapter fixes."""
    for event in events[:100]:
        logger.log(logging.INFO if event.ok else logging.WARNING,
                   "connector_adapter org=%s version=%s page=%s ok=%s error=%s", token.organization_id,
                   event.adapter_version, event.page_type, event.ok, event.error)
    return {"received": min(len(events), 100)}
