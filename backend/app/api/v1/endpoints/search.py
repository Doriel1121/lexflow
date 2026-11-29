from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.dependencies import get_db, get_current_active_user, apply_user_org_filter
from app.db.models.user import User as DBUser
from app.db.models.document import Document as DBDocument
from app.db.models.case import Case as DBCase
from app.db.models.client import Client as DBClient
from app.schemas.search import GlobalSearchResult
from app.api.v1.endpoints.cases import case_list_query, case_list_rows
from app.core.search_text import contains_pattern

router = APIRouter()

@router.get("/", response_model=GlobalSearchResult)
async def global_search(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(get_current_active_user),
    query: str = Query(..., min_length=2, description="The search term"),
    limit_per_type: int = Query(5, ge=1, le=20, description="Max results per category")
):
    """
    Search across multiple entities (Cases, Documents, Clients) and return categorized results.
    """
    user_org_id = current_user.organization_id
    user_id = current_user.id
    user_role = current_user.role.value if current_user.role else None

    # 1. Search Documents (by filename)
    doc_query = select(DBDocument).options(
        selectinload(DBDocument.tags),
        selectinload(DBDocument.summary),
        selectinload(DBDocument.document_metadata)
    ).filter(DBDocument.filename.ilike(contains_pattern(query), escape="\\"))
    doc_query = apply_user_org_filter(doc_query, DBDocument, user_id, user_org_id, user_role)
    doc_query = doc_query.limit(limit_per_type)
    
    # 2. Search Cases (by title) — the light list row, with everything it shows loaded in
    # the same query (the full case's notes/documents/deadlines are never loaded here).
    case_query = case_list_query().filter(DBCase.title.ilike(contains_pattern(query), escape="\\"))
    case_query = apply_user_org_filter(case_query, DBCase, user_id, user_org_id, user_role)
    case_query = case_query.order_by(DBCase.updated_at.desc()).limit(limit_per_type)
    
    # 3. Search Clients (by name)
    client_query = select(DBClient).filter(DBClient.name.ilike(contains_pattern(query), escape="\\"))
    # Clients are always organization-scoped (no admin bypass).
    if user_org_id is None:
        return GlobalSearchResult()
    client_query = client_query.where(DBClient.organization_id == user_org_id)
    client_query = client_query.limit(limit_per_type)

    # Execute all queries
    doc_results = await db.execute(doc_query)
    case_results = await db.execute(case_query)
    client_results = await db.execute(client_query)

    return GlobalSearchResult(
        documents=list(doc_results.scalars().all()),
        cases=case_list_rows(case_results),
        clients=list(client_results.scalars().all())
    )
