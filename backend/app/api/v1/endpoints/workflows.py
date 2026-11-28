from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.celery import safe_task_delay
from app.core.dependencies import RoleChecker, get_current_org, get_db
from app.core.legal_workflow_constants import (
    CourtBundleStatus,
    LegalDraftStatus,
    WorkflowStatus as WFStatus,
)
from app.crud.legal_workflow import legal_workflow_crud
from app.db.models.legal_workflow import (
    CourtBundle as DBCourtBundle,
    CourtBundleItem as DBCourtBundleItem,
    LegalArtifact as DBLegalArtifact,
    LegalDraft as DBLegalDraft,
    WorkflowEvent as DBWorkflowEvent,
)
from app.db.models.user import User as DBUser, UserRole
from app.schemas.legal_workflow import (
    CourtBundleCreate,
    CourtBundleSummary,
    LegalDraft,
    LegalDraftCreate,
    LegalDraftUpdate,
    LegalWorkflowCreate,
    LegalWorkflowDetail,
    WorkflowEvent,
)
from app.services.workflow_engine import workflow_engine
from app.workers.workflow_tasks import run_ai_drafting_step, run_bundle_assembly_step, start_workflow_task

router = APIRouter()


class DraftRevisionRequest(BaseModel):
    instructions: Optional[str] = None


def _require_org(org_id: int | None) -> int:
    if org_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Organization context is required")
    return org_id


def _workflow_detail(workflow) -> Dict[str, Any]:
    events = sorted(workflow.events or [], key=lambda event: event.created_at or 0, reverse=True)[:25]
    bundle = None
    if workflow.final_bundle_id and workflow.bundles:
        bundle = next((item for item in workflow.bundles if item.id == workflow.final_bundle_id), None)
    if bundle is None and workflow.bundles:
        bundle = sorted(workflow.bundles, key=lambda item: item.created_at or 0, reverse=True)[0]

    return {
        "id": workflow.id,
        "organization_id": workflow.organization_id,
        "case_id": workflow.case_id,
        "workflow_type": workflow.workflow_type,
        "status": workflow.status,
        "current_step_key": workflow.current_step_key,
        "source_document_id": workflow.source_document_id,
        "active_draft_id": workflow.active_draft_id,
        "final_bundle_id": workflow.final_bundle_id,
        "assigned_user_id": workflow.assigned_user_id,
        "created_by_user_id": workflow.created_by_user_id,
        "metadata": workflow.metadata_json or {},
        "error": workflow.error,
        "started_at": workflow.started_at,
        "completed_at": workflow.completed_at,
        "created_at": workflow.created_at,
        "updated_at": workflow.updated_at,
        "steps": sorted(workflow.steps or [], key=lambda step: step.ordinal),
        "drafts": sorted(workflow.drafts or [], key=lambda draft: draft.created_at or 0, reverse=True),
        "bundle": bundle,
        "recent_events": events,
    }


# =============================================================================
# Workflow CRUD Endpoints
# =============================================================================

@router.post("/workflows", response_model=LegalWorkflowDetail, status_code=status.HTTP_201_CREATED)
async def create_workflow(
    workflow_in: LegalWorkflowCreate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: int | None = Depends(get_current_org),
):
    try:
        workflow = await workflow_engine.create_workflow(
            db,
            workflow_in,
            created_by_user_id=current_user.id,
            organization_id=_require_org(org_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _workflow_detail(workflow)


@router.get("/workflows/{workflow_id}", response_model=LegalWorkflowDetail)
async def get_workflow(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, _require_org(org_id))
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return _workflow_detail(workflow)


@router.get("/cases/{case_id}/workflows", response_model=List[LegalWorkflowDetail])
async def list_case_workflows(
    case_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
    skip: int = 0,
    limit: int = 100,
):
    try:
        workflows = await legal_workflow_crud.list_case_workflows(db, case_id, _require_org(org_id), skip=skip, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return [_workflow_detail(workflow) for workflow in workflows]


@router.post("/workflows/{workflow_id}/start", response_model=LegalWorkflowDetail)
async def start_workflow(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: int | None = Depends(get_current_org),
):
    organization_id = _require_org(org_id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    safe_task_delay(start_workflow_task, workflow_id=workflow_id, organization_id=organization_id)
    await workflow_engine.start_workflow(db, workflow_id, organization_id, actor_user_id=current_user.id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    return _workflow_detail(workflow)


@router.post("/workflows/{workflow_id}/cancel", response_model=LegalWorkflowDetail)
async def cancel_workflow(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: int | None = Depends(get_current_org),
):
    try:
        workflow = await workflow_engine.cancel_workflow(db, workflow_id, _require_org(org_id), current_user.id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _workflow_detail(workflow)


@router.post("/workflows/{workflow_id}/retry-step/{step_key}", response_model=LegalWorkflowDetail)
async def retry_step(
    workflow_id: int,
    step_key: str,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: int | None = Depends(get_current_org),
):
    organization_id = _require_org(org_id)
    try:
        await workflow_engine.retry_step(db, workflow_id, organization_id, step_key, current_user.id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    safe_task_delay(run_ai_drafting_step, workflow_id=workflow_id, organization_id=organization_id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return _workflow_detail(workflow)


@router.get("/workflows/{workflow_id}/events", response_model=List[WorkflowEvent])
async def get_workflow_events(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
    skip: int = 0,
    limit: int = 100,
):
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, _require_org(org_id))
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    result = await db.execute(
        select(DBWorkflowEvent)
        .where(DBWorkflowEvent.workflow_id == workflow_id)
        .order_by(DBWorkflowEvent.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


# =============================================================================
# Draft Endpoints  (Milestone 7)
# =============================================================================

@router.get("/workflows/{workflow_id}/drafts", response_model=List[LegalDraft])
async def list_drafts(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """List all drafts for a workflow, newest first."""
    organization_id = _require_org(org_id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    result = await db.execute(
        select(DBLegalDraft)
        .where(DBLegalDraft.workflow_id == workflow_id, DBLegalDraft.organization_id == organization_id)
        .order_by(DBLegalDraft.version.desc(), DBLegalDraft.created_at.desc())
    )
    return list(result.scalars().all())


@router.post("/workflows/{workflow_id}/drafts", response_model=LegalDraft, status_code=status.HTTP_201_CREATED)
async def create_draft(
    workflow_id: int,
    draft_in: LegalDraftCreate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: int | None = Depends(get_current_org),
):
    """Manually create or attach a draft to a workflow."""
    organization_id = _require_org(org_id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    draft = await legal_workflow_crud.create_draft(db, workflow, draft_in, created_by_user_id=current_user.id)
    return draft


@router.patch("/drafts/{draft_id}", response_model=LegalDraft)
async def update_draft(
    draft_id: int,
    draft_in: LegalDraftUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
    org_id: int | None = Depends(get_current_org),
):
    """
    Autosave draft content. Supports optimistic versioning:
    if draft_in.version is provided and doesn't match current version,
    a new version is created instead of overwriting.
    """
    organization_id = _require_org(org_id)

    # Load existing draft
    result = await db.execute(
        select(DBLegalDraft).where(
            DBLegalDraft.id == draft_id,
            DBLegalDraft.organization_id == organization_id,
        )
    )
    draft = result.scalars().first()
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")

    # Optimistic version check: if client sends a version and it's stale, create new version
    if draft_in.version is not None and draft_in.version != draft.version:
        new_draft_in = LegalDraftCreate(
            title=draft_in.title or draft.title,
            content_json=draft_in.content_json or draft.content_json,
            content_text=draft_in.content_text or draft.content_text,
            html_snapshot=draft_in.html_snapshot or draft.html_snapshot,
            status=draft.status,
            editor_format=draft.editor_format,
            source_document_id=draft.source_document_id,
            created_by=getattr(current_user, "email", "user"),
        )
        workflow = await legal_workflow_crud.get_workflow(db, draft.workflow_id, organization_id)
        if not workflow:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parent workflow not found")
        new_draft = await legal_workflow_crud.create_draft(db, workflow, new_draft_in, created_by_user_id=current_user.id)
        new_draft.version = draft.version + 1
        new_draft.parent_draft_id = draft.id
        await db.commit()
        await db.refresh(new_draft)
        return new_draft

    # In-place update (autosave)
    updated = await legal_workflow_crud.update_draft(db, draft_id, organization_id, draft_in)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")
    return updated


@router.post("/drafts/{draft_id}/approve", response_model=LegalDraft)
async def approve_draft(
    draft_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER])),
    org_id: int | None = Depends(get_current_org),
):
    """
    Approve a draft. Sets approved fields, transitions workflow to
    APPROVED_FOR_ASSEMBLY, and publishes a WebSocket update.
    """
    organization_id = _require_org(org_id)
    draft = await legal_workflow_crud.approve_draft(db, draft_id, organization_id, current_user.id)
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")

    await workflow_engine.publish_workflow_update(
        db, draft.workflow_id, organization_id, "Draft approved – ready for bundle assembly"
    )
    return draft


@router.post("/drafts/{draft_id}/request-revision", response_model=LegalDraft)
async def request_revision(
    draft_id: int,
    body: DraftRevisionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER])),
    org_id: int | None = Depends(get_current_org),
):
    """
    Request a revision. Sets draft status to REVISION_REQUESTED and
    transitions workflow to REVISION_REQUESTED so AI can re-draft.
    """
    organization_id = _require_org(org_id)

    result = await db.execute(
        select(DBLegalDraft).where(
            DBLegalDraft.id == draft_id,
            DBLegalDraft.organization_id == organization_id,
        )
    )
    draft = result.scalars().first()
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")

    draft.status = LegalDraftStatus.REVISION_REQUESTED.value
    await db.flush()

    workflow = await legal_workflow_crud.get_workflow(db, draft.workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")

    try:
        await workflow_engine.transition_workflow(
            db,
            workflow,
            WFStatus.REVISION_REQUESTED.value,
            actor_user_id=current_user.id,
            event_type="draft.revision_requested",
            payload={"draft_id": draft.id, "instructions": body.instructions or ""},
        )
    except ValueError:
        pass  # Already in that state – not a fatal error

    if body.instructions:
        meta = dict(workflow.metadata_json or {})
        meta["drafting_instructions"] = body.instructions
        workflow.metadata_json = meta

    await db.commit()
    await db.refresh(draft)
    await workflow_engine.publish_workflow_update(
        db, draft.workflow_id, organization_id, "Revision requested"
    )
    return draft


# =============================================================================
# Bundle Endpoints  (Milestone 10)
# =============================================================================

@router.post("/workflows/{workflow_id}/bundle", response_model=CourtBundleSummary, status_code=status.HTTP_201_CREATED)
async def create_bundle(
    workflow_id: int,
    bundle_in: CourtBundleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER])),
    org_id: int | None = Depends(get_current_org),
):
    """Create a court bundle for an approved workflow."""
    organization_id = _require_org(org_id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    if workflow.status not in {
        WFStatus.APPROVED_FOR_ASSEMBLY.value,
        WFStatus.ASSEMBLING_BUNDLE.value,
        WFStatus.ASSEMBLY_FAILED.value,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Bundle can only be created from APPROVED_FOR_ASSEMBLY state. Current: {workflow.status}",
        )
    bundle = await legal_workflow_crud.create_bundle(db, workflow, bundle_in)
    return bundle


@router.get("/bundles/{bundle_id}", response_model=CourtBundleSummary)
async def get_bundle(
    bundle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """Get bundle status and manifest."""
    organization_id = _require_org(org_id)
    result = await db.execute(
        select(DBCourtBundle).where(
            DBCourtBundle.id == bundle_id,
            DBCourtBundle.organization_id == organization_id,
        )
    )
    bundle = result.scalars().first()
    if not bundle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bundle not found")
    return bundle


@router.post("/bundles/{bundle_id}/assemble", response_model=CourtBundleSummary)
async def assemble_bundle(
    bundle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER])),
    org_id: int | None = Depends(get_current_org),
):
    """Trigger bundle assembly (queues Celery task)."""
    organization_id = _require_org(org_id)
    result = await db.execute(
        select(DBCourtBundle).where(
            DBCourtBundle.id == bundle_id,
            DBCourtBundle.organization_id == organization_id,
        )
    )
    bundle = result.scalars().first()
    if not bundle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bundle not found")

    bundle.status = CourtBundleStatus.ASSEMBLING.value

    # Transition workflow status to ASSEMBLING_BUNDLE
    workflow = await legal_workflow_crud.get_workflow(db, bundle.workflow_id, organization_id)
    if workflow:
        await workflow_engine.transition_workflow(
            db, workflow, WFStatus.ASSEMBLING_BUNDLE.value, actor_user_id=current_user.id
        )

    await db.commit()
    await db.refresh(bundle)

    safe_task_delay(run_bundle_assembly_step, workflow_id=bundle.workflow_id, organization_id=organization_id)
    return bundle


@router.get("/bundles/{bundle_id}/download")
async def download_bundle(
    bundle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """Get download URL for the final bundle artifact."""
    organization_id = _require_org(org_id)
    result = await db.execute(
        select(DBCourtBundle).where(
            DBCourtBundle.id == bundle_id,
            DBCourtBundle.organization_id == organization_id,
        )
    )
    bundle = result.scalars().first()
    if not bundle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bundle not found")
    if bundle.status != CourtBundleStatus.READY.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Bundle is not yet ready for download")
    if not bundle.final_artifact_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Final artifact not yet available")

    artifact_result = await db.execute(
        select(DBLegalArtifact).where(DBLegalArtifact.id == bundle.final_artifact_id)
    )
    artifact = artifact_result.scalars().first()
    if not artifact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact record not found")

    # Never hand out the stored reference: mint a short-lived URL per request.
    from app.core.config import settings
    from app.services.storage import storage_service

    key = storage_service.key_from_reference(artifact.storage_url)
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact file not available")
    url = await storage_service.presigned_url(
        key, filename=artifact.filename or "bundle.pdf", disposition="attachment", ttl=settings.SIGNED_URL_TTL_SECONDS
    )
    if url is None:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Bundle download requires object storage")
    return {
        "download_url": url,
        "filename": artifact.filename,
        "size_bytes": artifact.size_bytes,
        "expires_in": settings.SIGNED_URL_TTL_SECONDS,
    }


@router.get("/bundles/{bundle_id}/chunks")
async def get_bundle_chunks(
    bundle_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """List all court-sized chunk artifacts for a bundle."""
    organization_id = _require_org(org_id)
    result = await db.execute(
        select(DBCourtBundle).where(
            DBCourtBundle.id == bundle_id,
            DBCourtBundle.organization_id == organization_id,
        )
    )
    bundle = result.scalars().first()
    if not bundle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bundle not found")

    items_result = await db.execute(
        select(DBCourtBundleItem)
        .where(DBCourtBundleItem.bundle_id == bundle_id)
        .order_by(DBCourtBundleItem.sort_order)
    )
    items = list(items_result.scalars().all())
    return [
        {
            "id": item.id,
            "label": item.label,
            "item_type": item.item_type,
            "sort_order": item.sort_order,
            "artifact_id": item.artifact_id,
            "page_start": item.page_start,
            "page_end": item.page_end,
            "redaction_status": item.redaction_status,
        }
        for item in items
    ]


# =============================================================================
# Court Filing Copilot (נט המשפט): start from a document, exhibits, checklist,
# filing record, per-volume download
# =============================================================================
from datetime import datetime as _dt  # noqa: E402

from app.services import court_filing  # noqa: E402

_LAWYER_ROLES = [UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER]
_PREPARER_ROLES = [UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT]


class StartFromDocumentRequest(BaseModel):
    document_id: int
    response_type: str = "notice_to_court"
    case_id: Optional[int] = None
    instructions: Optional[str] = None


class ExhibitSpec(BaseModel):
    document_id: int
    label: Optional[str] = None


class ExhibitsUpdate(BaseModel):
    exhibits: List[ExhibitSpec]


class MarkFiledRequest(BaseModel):
    reference: Optional[str] = None
    filed_at: Optional[_dt] = None
    notes: Optional[str] = None
    deadline_ids: List[int] = []


async def _workflow_or_404(db: AsyncSession, workflow_id: int, organization_id: int):
    workflow = await legal_workflow_crud.get_workflow(db, workflow_id, organization_id)
    if not workflow:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return workflow


@router.post("/workflows/from-document", response_model=LegalWorkflowDetail, status_code=status.HTTP_201_CREATED)
async def start_from_document(
    body: StartFromDocumentRequest,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(_PREPARER_ROLES)),
    org_id: int | None = Depends(get_current_org),
):
    """'Prepare response' on a court document: link it to its case, create the workflow with
    the response type, and start it (the AI draft follows once the document is processed)."""
    from app.core.legal_workflow_constants import ResponseType
    from app.db.models.case import Case
    from app.db.models.document import Document

    organization_id = _require_org(org_id)
    valid_types = {t.value for t in ResponseType}
    if body.response_type not in valid_types:
        raise HTTPException(status_code=422, detail=f"response_type must be one of {sorted(valid_types)}")
    doc = await db.get(Document, body.document_id)
    if not doc or doc.organization_id != organization_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    case_id = body.case_id or doc.case_id
    if not case_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose the case this response belongs to")
    case = await db.get(Case, case_id)
    if not case or case.organization_id != organization_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    if not doc.case_id:
        doc.case_id = case_id  # the court document now belongs to the case
    # Its court case number now routes future documents and hearings to this case.
    from app.db.models.document_metadata import DocumentMetadata
    from app.services import court_links

    stored_numbers = (
        await db.execute(select(DocumentMetadata.case_numbers).where(DocumentMetadata.document_id == doc.id))
    ).scalar()
    # The text's own form keeps the court prefix ('ת"א 34567-08-26'); AI metadata often drops it.
    numbers = court_links.numbers_in((doc.content or "")[:4000]) or list(stored_numbers or [])
    await court_links.link_numbers_to_case(db, organization_id, case_id, numbers)
    if numbers:
        metadata_hint = court_links.normalize_number(numbers[0])
    else:
        metadata_hint = ""

    metadata: Dict[str, Any] = {"response_type": body.response_type}
    if metadata_hint:
        metadata["case_number"] = metadata_hint
    if body.instructions:
        metadata["drafting_instructions"] = body.instructions.strip()[:4000]
    workflow = await workflow_engine.create_workflow(
        db,
        LegalWorkflowCreate(case_id=case_id, source_document_id=doc.id, metadata=metadata),
        created_by_user_id=current_user.id,
        organization_id=organization_id,
    )
    await workflow_engine.start_workflow(db, workflow.id, organization_id, actor_user_id=current_user.id)
    safe_task_delay(start_workflow_task, workflow_id=workflow.id, organization_id=organization_id)
    workflow = await legal_workflow_crud.get_workflow(db, workflow.id, organization_id)
    return _workflow_detail(workflow)


async def _exhibits_view(db: AsyncSession, workflow) -> Dict[str, Any]:
    from app.services.legal_drafting import extract_exhibit_references

    documents = await court_filing.case_documents(db, workflow)
    by_id = {d.id: d for d in documents}
    meta = workflow.metadata_json or {}
    draft = await court_filing.approved_draft(db, workflow)
    if draft is None and workflow.active_draft_id:
        draft = await db.get(DBLegalDraft, workflow.active_draft_id)
    references = extract_exhibit_references((draft.content_text if draft else "") or "") or meta.get(
        "exhibit_references", []
    )
    chosen = []
    for number, spec in enumerate(meta.get("exhibits") or [], start=1):
        doc = by_id.get(spec.get("document_id"))
        chosen.append({
            "number": number,
            "document_id": spec.get("document_id"),
            "label": spec.get("label") or "",
            "filename": doc.filename if doc else None,
            "missing": doc is None,
        })
    return {
        "exhibits": chosen,
        "references": references,
        "suggestions": court_filing.suggest_exhibits(references, documents),
        "candidates": [
            {
                "id": d.id,
                "filename": d.filename,
                "classification": d.classification,
                "page_count": d.page_count,
                "created_at": d.created_at,
                "is_source": d.id == workflow.source_document_id,
            }
            for d in documents
        ],
    }


@router.get("/workflows/{workflow_id}/exhibits")
async def get_exhibits(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """Chosen exhibits, the 'נספח N' references in the draft, suggestions and candidates."""
    workflow = await _workflow_or_404(db, workflow_id, _require_org(org_id))
    return await _exhibits_view(db, workflow)


@router.put("/workflows/{workflow_id}/exhibits")
async def update_exhibits(
    workflow_id: int,
    body: ExhibitsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(_PREPARER_ROLES)),
    org_id: int | None = Depends(get_current_org),
):
    """Set the exhibits in order (נספח 1, 2, ...). Only documents of this case may be chosen."""
    organization_id = _require_org(org_id)
    workflow = await _workflow_or_404(db, workflow_id, organization_id)
    if workflow.status in {WFStatus.SUBMITTED.value, WFStatus.CANCELLED.value, WFStatus.ARCHIVED.value}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This filing is closed")
    allowed = {d.id for d in await court_filing.case_documents(db, workflow)}
    seen: set = set()
    exhibits = []
    for spec in body.exhibits[:200]:
        if spec.document_id not in allowed:
            raise HTTPException(status_code=422, detail=f"Document {spec.document_id} is not in this case")
        if spec.document_id in seen:
            raise HTTPException(status_code=422, detail=f"Document {spec.document_id} is listed twice")
        seen.add(spec.document_id)
        exhibits.append({"document_id": spec.document_id, "label": (spec.label or "").strip()[:200]})
    meta = dict(workflow.metadata_json or {})
    meta["exhibits"] = exhibits
    meta["exhibits_updated_at"] = _dt.utcnow().isoformat()
    workflow.metadata_json = meta
    await db.commit()
    workflow = await _workflow_or_404(db, workflow_id, organization_id)
    return await _exhibits_view(db, workflow)


@router.get("/workflows/{workflow_id}/filing-checklist")
async def filing_checklist(
    workflow_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """Pre-filing checks before uploading to נט המשפט, plus the deadlines this filing may close."""
    workflow = await _workflow_or_404(db, workflow_id, _require_org(org_id))
    result = await court_filing.build_checklist(db, workflow)
    result["deadlines"] = [
        {
            "id": d.id,
            "date": d.deadline_date,
            "type": getattr(d.deadline_type, "value", d.deadline_type),
            "description": d.description,
            "status": d.status,
        }
        for d in await court_filing.open_deadlines(db, workflow)
    ]
    result["filing"] = (workflow.metadata_json or {}).get("filing")
    return result


@router.post("/workflows/{workflow_id}/mark-filed", response_model=LegalWorkflowDetail)
async def mark_filed(
    workflow_id: int,
    body: MarkFiledRequest,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(_LAWYER_ROLES)),
    org_id: int | None = Depends(get_current_org),
):
    """Record the filing in נט המשפט: reference, date, deadlines it satisfied. Refused while the
    pre-filing checklist has errors."""
    organization_id = _require_org(org_id)
    workflow = await _workflow_or_404(db, workflow_id, organization_id)
    checklist = await court_filing.build_checklist(db, workflow)
    if not checklist["ready"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "checklist_errors", "items": [i for i in checklist["items"] if i["status"] == "error"]},
        )
    try:
        await court_filing.mark_filed(
            db, workflow, user_id=current_user.id, filed_at=body.filed_at, reference=body.reference or "",
            notes=body.notes or "", deadline_ids=body.deadline_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _workflow_detail(await _workflow_or_404(db, workflow_id, organization_id))


@router.get("/bundles/{bundle_id}/volumes/{item_id}/download")
async def download_bundle_volume(
    bundle_id: int,
    item_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """Signed URL for one volume ('<title> - חלק 2 מתוך 3.pdf') — what gets uploaded."""
    from app.core.config import settings
    from app.services.storage import storage_service

    organization_id = _require_org(org_id)
    bundle = (
        await db.execute(
            select(DBCourtBundle).where(DBCourtBundle.id == bundle_id, DBCourtBundle.organization_id == organization_id)
        )
    ).scalars().first()
    if not bundle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bundle not found")
    item = (
        await db.execute(
            select(DBCourtBundleItem).where(DBCourtBundleItem.id == item_id, DBCourtBundleItem.bundle_id == bundle_id)
        )
    ).scalars().first()
    artifact = await db.get(DBLegalArtifact, item.artifact_id) if item and item.artifact_id else None
    key = storage_service.key_from_reference(artifact.storage_url) if artifact else None
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Volume not found")
    url = await storage_service.presigned_url(
        key, filename=artifact.filename or "volume.pdf", disposition="attachment", ttl=settings.SIGNED_URL_TTL_SECONDS
    )
    if url is None:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Download requires object storage")
    return {"download_url": url, "filename": artifact.filename, "size_bytes": artifact.size_bytes,
            "expires_in": settings.SIGNED_URL_TTL_SECONDS}


# ── Dashboard: filings that wait for a person ──────────────────────────────

_ATTENTION_STATUSES = {
    WFStatus.PENDING_HUMAN_REVIEW.value: "review",
    WFStatus.IN_HUMAN_REVIEW.value: "review",
    WFStatus.REVISION_REQUESTED.value: "review",
    WFStatus.READY_FOR_COURT_SUBMISSION.value: "file",
    WFStatus.AI_DRAFT_FAILED.value: "failed",
    WFStatus.ASSEMBLY_FAILED.value: "failed",
    WFStatus.INGESTION_FAILED.value: "failed",
}


@router.get("/attention/workflows")
async def workflows_needing_attention(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    org_id: int | None = Depends(get_current_org),
):
    """Responses waiting for the lawyer: a draft to approve, a package ready to file in
    נט המשפט, or a step that failed. Newest activity first."""
    from app.db.models.case import Case
    from app.db.models.legal_workflow import LegalWorkflow as LegalWorkflowModel

    organization_id = _require_org(org_id)
    rows = (
        await db.execute(
            select(LegalWorkflowModel, Case.title)
            .join(Case, Case.id == LegalWorkflowModel.case_id)
            .where(
                LegalWorkflowModel.organization_id == organization_id,
                LegalWorkflowModel.status.in_(list(_ATTENTION_STATUSES)),
            )
            .order_by(LegalWorkflowModel.updated_at.desc())
            .limit(20)
        )
    ).all()
    return [
        {
            "id": wf.id, "case_id": wf.case_id, "case_title": case_title, "status": wf.status,
            "action": _ATTENTION_STATUSES.get(wf.status), "response_type": (wf.metadata_json or {}).get("response_type"),
            "case_number": (wf.metadata_json or {}).get("case_number"), "updated_at": wf.updated_at,
        }
        for wf, case_title in rows
    ]
