from typing import List, Optional
import logging
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, BackgroundTasks, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload
from sqlalchemy import or_, select, desc, func


from app.core.config import settings
from app.core.dependencies import (
    TENANT_WRITE_ROLES,
    RoleChecker,
    apply_user_org_filter,
    ensure_same_org,
    get_db,
    verify_resource_access,
)
from app.db.models.user import User as DBUser, UserRole
from app.schemas.document import DocumentCreate, DocumentUpdate, Document as DocumentSchema, DocumentDetail, DocumentListItem
from app.schemas.summary import SummaryCreate, Summary as SummarySchema # Import Summary Schemas
from app.schemas.document_metadata import DocumentMetadata as DocumentMetadataSchema, DocumentMetadataCreate
from app.crud.document import document_crud
from app.crud.tag import crud_tag
from app.crud.summary import crud_summary # Import CRUD for Summary
from app.crud.document_metadata import crud_document_metadata
from app.db.models.document import Document as DBDocument, DocumentChunk, DocumentProcessingStatus
from app.db.models.tag import Tag as DBTag
from app.services.llm import llm_service # Import LLM Service for summary generation
from app.services.metadata_extraction import metadata_extraction_service
from app.services.audit import log_audit
from app.services.smart_collections import smart_collections_service

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/recent")
async def get_recent_documents(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),  # any active role
    limit: int = 5
):
    """
    Get recent documents for dashboard.
    """
    # Store values before query
    user_org_id = current_user.organization_id
    user_id = current_user.id
    user_role = current_user.role.value if current_user.role else None
    
    query = select(DBDocument).order_by(
        desc(DBDocument.created_at),
        desc(DBDocument.id),
    ).limit(limit)
    query = apply_user_org_filter(query, DBDocument, user_id, user_org_id, user_role)
    
    result = await db.execute(query)
    documents = result.scalars().all()
    
    return [{
        "id": d.id,
        "filename": d.filename,
        "case_id": d.case_id,
        "classification": d.classification or "Unknown",
        "created_at": d.created_at.isoformat() if d.created_at else None
    } for d in documents]

@router.post("/", response_model=DocumentSchema, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile,
    request: Request,
    case_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """Upload a document and queue OCR + AI analysis.

    The file is streamed to tenant-prefixed object storage (size-limited,
    content-checked, hashed, optionally malware-scanned), a PENDING row is created
    and processing is queued. The UI follows progress via WebSocket events and
    ``GET /{id}/status``.
    """
    from app.db.models.case import Case as DBCase
    from app.services import document_queue
    from app.services.storage import display_filename, storage_service

    org_id = current_user.organization_id
    if case_id:
        ensure_same_org(await db.get(DBCase, case_id), current_user, label="Case")

    from app.services.fairness import backlog_size

    if await backlog_size(db, org_id) >= settings.ORG_MAX_DOCUMENT_BACKLOG:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Your firm has many documents waiting to be processed. Please try again in a few minutes.",
            headers={"Retry-After": "120"},
        )

    stored = await storage_service.store_upload(file, organization_id=org_id, category="docs")

    document_in = DocumentCreate(
        filename=display_filename(file.filename),
        s3_url=storage_service.reference_for(stored.key),
        case_id=case_id or None,
        content=None,
        classification="Pending Analysis",
        language=None,
        page_count=0,
    )
    try:
        document = await document_crud.create(
            db,
            document_in,
            current_user.id,
            org_id,
            storage_key=stored.key,
            content_sha256=stored.sha256,
            file_size_bytes=stored.size,
            commit=False,
        )
        skip_processing = (
            settings.ENABLE_TEST_UPLOAD_BYPASS
            and not settings.is_production_like
            and request.headers.get("X-LexFlow-Test-Skip-Processing", "").lower() in {"1", "true", "yes"}
        )
        if skip_processing:
            document.processing_status = DocumentProcessingStatus.COMPLETED
            document.processing_stage = "test_upload_bypass"
            document.processing_progress = 100.0
            document.ai_health = {"test_upload_bypass": True}
            run_id = None
        else:
            run_id = document_queue.prepare_run(document)
        await db.commit()
    except Exception:
        await db.rollback()
        await storage_service.delete(stored.key)  # don't orphan the object
        raise

    document_id = document.id
    if run_id:
        document_queue.dispatch(
            document_id,
            file_ref=stored.key,
            user_id=current_user.id,
            organization_id=org_id,
            run_id=run_id,
        )

    await log_audit(
        db=db,
        event_type="document_upload",
        organization_id=org_id,
        user_id=current_user.id,
        resource_type="document",
        resource_id=str(document_id),
        metadata_json={"size": stored.size, "sha256": stored.sha256[:16]},
    )

    result = await db.execute(
        select(DBDocument)
        .options(
            selectinload(DBDocument.tags),
            selectinload(DBDocument.summary),
            selectinload(DBDocument.document_metadata),
        )
        .filter(DBDocument.id == document_id)
    )
    return result.scalars().first()


@router.get("/{document_id}/download-url")
async def get_document_download_url(
    document_id: int,
    disposition: str = "attachment",
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """Short-lived URL to view (``disposition=inline``) or download the original file.
    Every issuance is audited."""
    from app.core.security import create_download_token
    from app.services.storage import resolve_document_key, safe_filename, storage_service

    document = await db.get(DBDocument, document_id)
    verify_resource_access(document, current_user)
    key = resolve_document_key(document)
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not available")

    disposition = "inline" if disposition == "inline" else "attachment"
    ttl = settings.SIGNED_URL_TTL_SECONDS
    filename = safe_filename(document.filename, default=f"document-{document.id}")
    url = await storage_service.presigned_url(key, filename=filename, disposition=disposition, ttl=ttl)
    if url is None:  # local storage: stream through the API with a signed token
        token = create_download_token(document_id=document.id, user_id=current_user.id, disposition=disposition)
        url = f"{settings.PUBLIC_API_URL}/v1/files/{token}"

    await log_audit(
        db=db,
        event_type="document_view" if disposition == "inline" else "document_download",
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        resource_type="document",
        resource_id=str(document.id),
        metadata_json={},
    )
    return {"url": url, "filename": filename, "expires_in": ttl}


@router.get("/{document_id}/status")
async def get_document_status(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """
    Get real-time granular processing status of a document.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
        
    verify_resource_access(document, current_user)
    
    return {
        "id": document.id,
        "status": document.processing_status.value if document.processing_status else "pending",
        "stage": document.processing_stage,
        "progress": document.processing_progress,
        "processed_chunks": document.processed_chunks,
        "total_chunks": document.total_chunks,
        "embedding_failed_count": document.embedding_failed_count or 0,
        "ai_health": document.ai_health or {},
        "failure_reason": document.failure_reason,
    }

@router.get("/", response_model=List[DocumentListItem])
async def read_documents(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    skip: int = 0,
    limit: int = 100,
    tag: Optional[int] = None,
    search: Optional[str] = None
):
    """
    Retrieve documents filtered by user/organization and optionally by tag.
    """
    # Store org_id before query to avoid lazy loading
    user_org_id = current_user.organization_id
    user_id = current_user.id
    user_role = current_user.role.value if current_user.role else None
    
    safe_limit = max(1, min(limit, 100))
    query = select(DBDocument).options(
        load_only(
            DBDocument.id,
            DBDocument.filename,
            DBDocument.failure_reason,
            DBDocument.case_id,
            DBDocument.classification,
            DBDocument.language,
            DBDocument.page_count,
            DBDocument.processing_status,
            DBDocument.processing_stage,
            DBDocument.processing_progress,
            DBDocument.processed_chunks,
            DBDocument.total_chunks,
            DBDocument.embedding_failed_count,
            DBDocument.ai_health,
            DBDocument.uploaded_by_user_id,
            DBDocument.created_at,
            DBDocument.updated_at,
        ),
        selectinload(DBDocument.tags),
    )
    
    if tag:
        query = query.join(DBDocument.tags).filter(DBTag.id == tag)
    if search and search.strip():
        search_pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                DBDocument.filename.ilike(search_pattern),
                DBDocument.classification.ilike(search_pattern),
                DBDocument.content.ilike(search_pattern),
            )
        )
        
    query = apply_user_org_filter(query, DBDocument, user_id, user_org_id, user_role)
    query = query.order_by(
        desc(DBDocument.created_at),
        desc(DBDocument.id),
    ).offset(max(0, skip)).limit(safe_limit)
    
    result = await db.execute(query)
    documents = result.scalars().all()
    return documents

def _normalise_entities(raw: list) -> list:
    normalised = []
    for item in (raw or []):
        if isinstance(item, dict):
            normalised.append({
                "name": item.get("name", ""),
                "role": item.get("role", ""),
                "id_number": item.get("id_number"),
                "contact": item.get("contact"),
                "firm": item.get("firm"),
                "bar_number": item.get("bar_number"),
            })
        elif isinstance(item, str) and item.strip():
            normalised.append({
                "name": item,
                "role": "",
                "id_number": None,
                "contact": None,
                "firm": None,
                "bar_number": None,
            })
    return normalised

def _normalise_dates(raw: list) -> list:
    out = []
    for item in (raw or []):
        if isinstance(item, dict):
            out.append(item)
        elif isinstance(item, str) and item.strip():
            out.append({"date": item, "description": None, "type": None})
    return out

def _normalise_amounts(raw: list) -> list:
    out = []
    for item in (raw or []):
        if isinstance(item, dict):
            out.append(item)
        elif isinstance(item, str) and item.strip():
            out.append({
                "amount": item,
                "currency": None,
                "description": None,
                "payer": None,
                "payee": None,
            })
    return out

def _dedupe_ranked_documents(rows, limit: int):
    ranked_documents = []
    seen_doc_ids = set()

    for doc, _chunk_text, _distance in rows:
        if doc.id in seen_doc_ids:
            continue
        seen_doc_ids.add(doc.id)
        ranked_documents.append(doc)
        if len(ranked_documents) >= limit:
            break

    return ranked_documents

@router.get("/semantic-search", response_model=List[DocumentListItem])
async def search_documents_semantic(
    query: str,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
    limit: int = 10,
    threshold: float = 1.25
):
    """
    Perform a Semantic Search across all indexed document chunks.
    Routes to the PgVector similarity endpoint.
    """
    from app.db.models.document import DocumentChunk

    # 1. Generate an embedding vector for the user's search string
    from app.services.ai_utils import valid_embedding

    user_org_id = current_user.organization_id
    user_id = current_user.id
    user_role = current_user.role.value if current_user.role else None

    query_vector = await llm_service.generate_embedding(
        query,
        db=db,
        organization_id=user_org_id,
        task_type="embedding.document_search",
    )
    if not valid_embedding(query_vector):
        raise HTTPException(
            status_code=503,
            detail="Semantic search is unavailable (embedding service inactive or failed).",
        )
        
    # 2. Nearest chunks by cosine distance, scoped to the tenant. Ordering ONLY by the
    #    distance lets Postgres use the HNSW index; lexical boosting happens afterwards.
    distance = DocumentChunk.embedding.cosine_distance(query_vector)
    safe_limit = max(1, min(limit, 100))
    candidate_limit = max(safe_limit * 8, 50)
    threshold = max(0.0, threshold)

    nearest = (
        select(DocumentChunk.document_id, DocumentChunk.text_content, distance.label("distance"))
        .join(DBDocument, DBDocument.id == DocumentChunk.document_id)
        .where(DocumentChunk.embedding.isnot(None))
    )
    nearest = apply_user_org_filter(nearest, DBDocument, user_id, user_org_id, user_role)
    nearest = nearest.order_by(distance).limit(candidate_limit)
    from app.services.vector_search import tune_vector_search

    await tune_vector_search(db)
    rows = [r for r in (await db.execute(nearest)).all() if r.distance is not None and r.distance <= threshold]
    if not rows:
        return []

    needle = query.strip().lower()
    best: dict[int, tuple[int, float]] = {}
    for doc_id, chunk_text, dist in rows:
        lexical = 0 if needle and needle in (chunk_text or "").lower() else 1
        score = (lexical, float(dist))
        if doc_id not in best or score < best[doc_id]:
            best[doc_id] = score
    ordered_ids = [doc_id for doc_id, _ in sorted(best.items(), key=lambda kv: kv[1])][:safe_limit]

    docs_res = await db.execute(
        select(DBDocument)
        .options(selectinload(DBDocument.tags))
        .where(DBDocument.id.in_(ordered_ids))
    )
    by_id = {d.id: d for d in docs_res.scalars().all()}
    return [by_id[i] for i in ordered_ids if i in by_id]


@router.get("/{document_id}", response_model=DocumentDetail)
async def read_document_by_id(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """
    Get a specific document by ID with authorization check.
    """
    result = await db.execute(
        select(DBDocument)
        .options(
            load_only(
                DBDocument.id,
                DBDocument.filename,
                DBDocument.failure_reason,
                DBDocument.case_id,
                DBDocument.classification,
                DBDocument.language,
                DBDocument.page_count,
                DBDocument.processing_status,
                DBDocument.processing_stage,
                DBDocument.processing_progress,
                DBDocument.processed_chunks,
                DBDocument.total_chunks,
                DBDocument.embedding_failed_count,
                DBDocument.ai_health,
                DBDocument.uploaded_by_user_id,
                DBDocument.created_at,
                DBDocument.updated_at,
                DBDocument.organization_id,
            ),
            selectinload(DBDocument.tags),
        )
        .where(DBDocument.id == document_id)
    )
    document = result.scalar_one_or_none()
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    verify_resource_access(document, current_user)

    return document

@router.put("/{document_id}", response_model=DocumentSchema)
async def update_document(
    document_id: int,
    document_in: DocumentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)
    if document_in.case_id is not None:
        from app.db.models.case import Case as DBCase

        ensure_same_org(await db.get(DBCase, document_in.case_id), current_user, label="Case")

    await document_crud.update(db, document_id, document_in)
    
    # Audit Log
    await log_audit(
        db=db, 
        event_type="document_update", 
        organization_id=current_user.organization_id, 
        user_id=current_user.id,
        resource_type="document",
        resource_id=str(document.id),
        metadata_json={"fields": sorted(document_in.model_dump(exclude_unset=True))}
    )
    # Re-fetch with relationships eagerly loaded (refresh() leaves them lazy, which
    # cannot be loaded during async response serialization).
    return await document_crud.get(db, document_id)

@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """Delete a document. DB rows (chunks, embeddings, summary, metadata) go immediately
    so nothing stays searchable; the stored file is removed via a retried outbox."""
    from app.db.models.document import StorageDeletion
    from app.services.storage import resolve_document_key, storage_service

    document = await db.get(DBDocument, document_id)
    verify_resource_access(document, current_user)

    key = resolve_document_key(document)
    deletion = None
    if key:
        deletion = StorageDeletion(storage_key=key, organization_id=document.organization_id)
        db.add(deletion)
    await db.delete(document)
    await db.commit()

    if deletion is not None and await storage_service.delete(key):
        await db.delete(deletion)
        await db.commit()

    await log_audit(
        db=db,
        event_type="document_delete",
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        resource_type="document",
        resource_id=str(document_id),
        metadata_json={},
    )
    return


@router.post("/{document_id}/classify", response_model=DocumentSchema)
async def classify_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """
    Deprecated: classification is set during document processing from AI document_type.
    Re-runs intelligence on existing content when invoked manually.
    """
    from app.services.collections_analysis import (
        build_ai_analysis_for_collections,
        classification_from_analysis,
    )

    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)

    if not document.content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Document has no extracted text yet.",
        )

    ai_analysis = await build_ai_analysis_for_collections(
        document.content, document.filename, language=document.language
    )
    document.classification = classification_from_analysis(ai_analysis)
    health = dict(document.ai_health or {})
    health["analysis"] = "ok"
    document.ai_health = health
    await db.commit()
    await db.refresh(document)

    await log_audit(
        db=db,
        event_type="document_classify",
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        resource_type="document",
        resource_id=str(document.id),
        metadata_json={"classification": document.classification},
    )

    return document

@router.post("/{document_id}/tags", response_model=DocumentSchema)
async def add_tag_to_document(
    document_id: int,
    tag_name: str, # Allow creating new tag or using existing by name
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)

    tag_name = (tag_name or "").strip()
    if not tag_name or len(tag_name) > 100:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid tag name")
    tag = await crud_tag.find_or_create(db, tag_name, organization_id=current_user.organization_id)
    
    document = await document_crud.add_tag_to_document(db, document_id, tag.id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document or Tag not found")
    return document

@router.delete("/{document_id}/tags/{tag_id}", response_model=DocumentSchema)
async def remove_tag_from_document(
    document_id: int,
    tag_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)

    document = await document_crud.remove_tag_from_document(db, document_id, tag_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document or Tag not found")
    return document

@router.post("/{document_id}/summarize", response_model=SummarySchema, status_code=status.HTTP_201_CREATED)
async def trigger_document_summary(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """
    Trigger AI-based summarization for a document.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)
    
    if not document.content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Document has no content to summarize")
    
    # Check if a summary already exists
    existing_summary = await crud_summary.get_by_document_id(db, document_id)
    if existing_summary:
        return SummarySchema.model_validate(existing_summary) # Return existing summary

    # Simulate LLM processing
    summary_content = await llm_service.summarize_text(document.content)
    key_dates = await llm_service.extract_key_dates(document.content)
    parties = await llm_service.extract_parties(document.content)
    missing_docs_suggestion = await llm_service.suggest_missing_documents(document.content)

    summary_in = SummaryCreate(
        document_id=document_id,
        content=summary_content,
        key_dates=key_dates,
        parties=parties,
        missing_documents_suggestion=missing_docs_suggestion,
    )
    summary = await crud_summary.create(db, summary_in)
    return summary

@router.get("/{document_id}/summary", response_model=SummarySchema)
async def get_document_summary(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """
    Get the AI-generated summary for a specific document.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)

    summary = await crud_summary.get_by_document_id(db, document_id)
    if not summary:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Summary not found for this document")
    return {
        "id": summary.id,
        "document_id": summary.document_id,
        "content": summary.content,
        "key_dates": _normalise_dates(summary.key_dates),
        "parties": summary.parties or [],
        "missing_documents_suggestion": summary.missing_documents_suggestion,
        "created_at": summary.created_at,
        "updated_at": summary.updated_at,
    }



@router.get("/{document_id}/text")

async def get_document_text(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """
    Retrieve full OCR text, language, and page count for a document.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)
    
    if not document.content:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No OCR text available for this document")
    
    return {
        "id": document.id,
        "filename": document.filename,
        "content": document.content,
        "language": document.language or "unknown",
        "page_count": document.page_count or 0,
    }

@router.get("/{document_id}/metadata", response_model=DocumentMetadataSchema)
async def get_document_metadata(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """
    Retrieve extracted metadata (dates, entities, amounts, case numbers) for a document.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)
    
    metadata = await crud_document_metadata.get_by_document_id(db, document_id)
    if not metadata:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Metadata not found for this document")
    
    return {
        "id": metadata.id,
        "document_id": metadata.document_id,
        "dates": _normalise_dates(metadata.dates),
        "entities": _normalise_entities(metadata.entities),
        "amounts": _normalise_amounts(metadata.amounts),
        "case_numbers": metadata.case_numbers or [],
        "created_at": metadata.created_at,
        "updated_at": metadata.updated_at,
    }

@router.get("/{document_id}/intelligence")
async def get_document_intelligence(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(list(UserRole))),
):
    """
    Get comprehensive AI-extracted intelligence for a document.
    Returns structured data: metadata, summary, tags, classification.

    Entities are always returned as rich dicts:
      {name, role, id_number, contact, firm, bar_number}
    so the DocumentViewer Entities tab can render all fields without
    needing to normalise on the client side.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)

    metadata = await crud_document_metadata.get_by_document_id(db, document_id)
    summary = await crud_summary.get_by_document_id(db, document_id)

    result = await db.execute(
        select(DBDocument).options(selectinload(DBDocument.tags)).filter(DBDocument.id == document_id)
    )
    doc_with_tags = result.scalars().first()

    def _normalise_entities(raw: list) -> list:
        """
        Ensure every entity is a rich dict regardless of how it was
        originally stored (legacy plain strings, partial dicts, full dicts).
        """
        normalised = []
        for item in (raw or []):
            if isinstance(item, dict):
                normalised.append({
                    "name":       item.get("name", ""),
                    "role":       item.get("role", ""),
                    "id_number":  item.get("id_number"),
                    "contact":    item.get("contact"),
                    "firm":       item.get("firm"),
                    "bar_number": item.get("bar_number"),
                })
            elif isinstance(item, str) and item.strip():
                normalised.append({
                    "name": item, "role": "", "id_number": None,
                    "contact": None, "firm": None, "bar_number": None,
                })
        return normalised

    def _normalise_dates(raw: list) -> list:
        """Ensure dates are always dicts with {date, description, type}."""
        out = []
        for item in (raw or []):
            if isinstance(item, dict):
                out.append(item)
            elif isinstance(item, str) and item.strip():
                out.append({"date": item, "description": None, "type": None})
        return out

    def _normalise_amounts(raw: list) -> list:
        """Ensure amounts are always dicts with {amount, currency, description, payer, payee}."""
        out = []
        for item in (raw or []):
            if isinstance(item, dict):
                out.append(item)
            elif isinstance(item, str) and item.strip():
                out.append({"amount": item, "currency": None, "description": None,
                            "payer": None, "payee": None})
        return out

    return {
        "document_id": document.id,
        "filename":    document.filename,
        "classification": document.classification,
        "language":    document.language,
        "page_count":  document.page_count,
        "case_id":     document.case_id,
        "created_at":  document.created_at,
        "processing_status": (
            document.processing_status.value if document.processing_status else "pending"
        ),
        "metadata": {
            "dates":        _normalise_dates(metadata.dates if metadata else []),
            "entities":     _normalise_entities(metadata.entities if metadata else []),
            "amounts":      _normalise_amounts(metadata.amounts if metadata else []),
            "case_numbers": metadata.case_numbers if metadata else [],
        } if metadata else None,
        "summary": {
            "content":           summary.content if summary else None,
            "key_dates":         _normalise_dates(summary.key_dates if summary else []),
            "parties":           summary.parties if summary else [],
            "missing_documents": summary.missing_documents_suggestion if summary else None,
        } if summary else None,
        "tags": [tag.name for tag in doc_with_tags.tags] if doc_with_tags else [],
        "content_preview": document.content[:500] if document.content else None,
        "analysis_mode": (document.ai_health or {}).get("analysis_mode"),
        "chunks_analyzed": (document.ai_health or {}).get("chunks_analyzed"),
        "ai_health": document.ai_health or {},
    }

@router.post("/{document_id}/extract-metadata", response_model=DocumentMetadataSchema, status_code=status.HTTP_201_CREATED)
async def extract_document_metadata(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """
    Extract and store metadata from document text.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)
    
    if not document.content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Document has no content to extract metadata from")
    
    # Extract metadata
    extracted = await metadata_extraction_service.extract_metadata(
        document.content,
        document.language or "en"
    )
    
    # Check if metadata already exists
    existing_metadata = await crud_document_metadata.get_by_document_id(db, document_id)
    
    metadata_in = DocumentMetadataCreate(
        document_id=document_id,
        dates=extracted["dates"],
        entities=extracted["entities"],
        amounts=extracted["amounts"],
        case_numbers=extracted["case_numbers"],
    )
    
    if existing_metadata:
        metadata = await crud_document_metadata.update(db, document_id, metadata_in)
    else:
        metadata = await crud_document_metadata.create(db, metadata_in)

    # Same normalized shape as GET /{id}/metadata so clients handle one format.
    return {
        "id": metadata.id,
        "document_id": metadata.document_id,
        "dates": _normalise_dates(metadata.dates),
        "entities": _normalise_entities(metadata.entities),
        "amounts": _normalise_amounts(metadata.amounts),
        "case_numbers": metadata.case_numbers or [],
        "created_at": metadata.created_at,
        "updated_at": metadata.updated_at,
    }


@router.post("/{document_id}/assign-collections", status_code=status.HTTP_200_OK)
async def assign_document_to_collections(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """
    Manually trigger Smart Collections routing for a document that already has content.
    Use this to backfill existing documents that were uploaded before this feature was enabled.
    Returns a summary of collections assigned.
    """
    from app.services.collections_analysis import build_ai_analysis_for_collections

    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    verify_resource_access(document, current_user)

    if not document.content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Document has no content yet — wait for processing to complete.",
        )

    ai_analysis = await build_ai_analysis_for_collections(
        document.content, document.filename, language=document.language
    )

    # Run SmartCollections routing
    tags_before = {t.id for t in document.tags}
    await smart_collections_service.route_document_to_collections(db, document, ai_analysis)

    # Reload to see what was added
    updated = await document_crud.get(db, document_id)
    tags_after = updated.tags if updated else []
    new_tags = [t for t in tags_after if t.id not in tags_before]

    return {
        "document_id": document_id,
        "collections_assigned": len(new_tags),
        "collections": [{"id": t.id, "name": t.name, "category": t.category} for t in tags_after],
    }


@router.post("/assign-collections-bulk", status_code=status.HTTP_200_OK)
async def bulk_assign_collections(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ORG_ADMIN, UserRole.LAWYER])),
    background_tasks: BackgroundTasks = None,
):
    """
    Backfill Smart Collections for ALL documents in this organisation that have
    content but no collection tags yet. This is run once to catch up documents
    that were uploaded before the Smart Collections feature was enabled.
    Returns immediately and processes in the background.
    """
    from app.services.collections_analysis import build_ai_analysis_for_collections

    org_id = current_user.organization_id

    # Fetch all completed documents with content for this org
    query = (
        select(DBDocument)
        .options(selectinload(DBDocument.tags))
        .filter(
            DBDocument.organization_id == org_id,
            DBDocument.content.isnot(None),
        )
    )
    result = await db.execute(query)
    all_docs = result.scalars().all()

    # Filter to docs with no smart-collection tags
    COLLECTION_CATEGORIES = {"client_id", "project", "organization", "case_type", "document_type"}
    docs_needing_sync = [
        d for d in all_docs
        if not any(getattr(t, "category", None) in COLLECTION_CATEGORIES for t in d.tags)
    ]

    BULK_LIMIT = 50  # bounded work per request; call again for the rest
    remaining = max(0, len(docs_needing_sync) - BULK_LIMIT)
    docs_needing_sync = docs_needing_sync[:BULK_LIMIT]

    processed = 0
    for doc in docs_needing_sync:
        try:
            ai_analysis = await build_ai_analysis_for_collections(
                doc.content or "", doc.filename, language=doc.language
            )

            await smart_collections_service.route_document_to_collections(db, doc, ai_analysis)
            processed += 1
        except Exception as e:
            logger.warning("[Doc %s] Collection sync failed: %s", doc.id, type(e).__name__)

    return {
        "total_documents": len(all_docs),
        "synced": processed,
        "remaining": remaining,
        "already_categorized": len(all_docs) - len(docs_needing_sync) - remaining,
    }


@router.post("/retry-ai-analysis/{document_id}", status_code=status.HTTP_200_OK)
async def retry_ai_analysis(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_WRITE_ROLES)),
):
    """Re-run processing for a document (failed, partial, or completed without AI).
    Rejected while a run is actively making progress, so double clicks never pay twice."""
    from datetime import datetime, timedelta

    from app.services import document_queue
    from app.services.storage import resolve_document_key

    document = await db.get(DBDocument, document_id)
    verify_resource_access(document, current_user)

    heartbeat = document.last_heartbeat_at or document.updated_at
    active = document.processing_status in (DocumentProcessingStatus.PROCESSING, DocumentProcessingStatus.PENDING)
    if active and heartbeat and heartbeat > datetime.utcnow() - timedelta(minutes=10):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This document is already being processed.")

    key = resolve_document_key(document)
    if not key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The original file is no longer available.")

    document.processing_attempts = 0
    run_id = document_queue.prepare_run(document, stage="retry_queued")
    await db.commit()
    queued = document_queue.dispatch(
        document.id,
        file_ref=key,
        user_id=current_user.id,
        organization_id=document.organization_id,
        run_id=run_id,
    )
    return {
        "message": "Processing queued" if queued else "Processing will start shortly",
        "document_id": document_id,
        "status": "pending",
    }


@router.post("/reconcile-embedding/{document_id}", status_code=status.HTTP_200_OK)
async def reconcile_embedding(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(
        RoleChecker(TENANT_WRITE_ROLES)
    ),
):
    """
    Repair a document stuck in the embedding stage by reconciling DB state with
    actual chunk embeddings. This is safe to run multiple times.
    """
    document = await document_crud.get(db, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    verify_resource_access(document, current_user)

    total_chunks = int(document.total_chunks or 0)
    if total_chunks <= 0:
        res_total = await db.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == document_id)
        )
        total_chunks = int(res_total.scalar() or 0)

    res_embedded = await db.execute(
        select(func.count(DocumentChunk.id)).where(
            DocumentChunk.document_id == document_id,
            DocumentChunk.embedding.isnot(None),
        )
    )
    embedded_chunks = int(res_embedded.scalar() or 0)

    missing = max(total_chunks - embedded_chunks, 0)
    document.total_chunks = total_chunks
    document.processed_chunks = total_chunks
    document.embedding_failed_count = missing
    document.processing_status = DocumentProcessingStatus.COMPLETED
    document.processing_progress = 100.0
    document.processing_stage = "completed" if missing == 0 else "completed_embedding_partial"

    health = dict(document.ai_health or {})
    health["embedding"] = "ok" if missing == 0 else "partial"
    document.ai_health = health

    await db.commit()

    return {
        "document_id": document_id,
        "total_chunks": total_chunks,
        "embedded_chunks": embedded_chunks,
        "missing_embeddings": missing,
        "processing_stage": document.processing_stage,
        "processing_status": document.processing_status.value,
    }
