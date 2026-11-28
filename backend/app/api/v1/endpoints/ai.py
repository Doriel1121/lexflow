import json
import logging
import asyncio
import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from redis.asyncio import Redis

from app.api import deps
from app.db.models.document import Document, DocumentChunk
from app.db.models.document_metadata import DocumentMetadata
from app.db.models.case import Case
from app.db.models.summary import Summary
from app.db.models.user import User as DBUser
from app.schemas.ai import AskAIRequest, AskAIResponse, Citation
from app.services.ai_quota import AIQuotaExceeded
from app.services.ask_ai_prompting import (
    ASK_AI_SYSTEM_PROMPT,
    AskAIIntent,
    attribute_citations,
    build_ask_ai_messages,
    build_ask_ai_prompt,
    build_document_brief,
    detect_ask_ai_intent,
    format_source,
    render_ask_ai_answer,
    verify_citations,
)
from app.services.llm import llm_service
from app.services.ai_policy import AIPolicyBlocked
from app.core.ai_router import AIIntent, AIRiskLevel
from app.core.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)

# Basic Redis setup for caching
redis_client = (
    Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    if hasattr(settings, "REDIS_URL")
    else None
)
CACHE_TTL = 3600  # 1 hour
CACHE_TIMEOUT_SECONDS = 2.0


def _routing_for_ask_ai_intent(intent: AskAIIntent) -> tuple[AIIntent, AIRiskLevel, bool]:
    if intent in {
        AskAIIntent.LEGAL_ANALYSIS,
        AskAIIntent.RISK_ANALYSIS,
        AskAIIntent.NEXT_STEPS,
        AskAIIntent.DRAFTING_REQUEST,
    }:
        return AIIntent.LEGAL_REASONING, AIRiskLevel.HIGH, True
    if intent == AskAIIntent.DEADLINES_OBLIGATIONS:
        return AIIntent.DOCUMENT_ANALYSIS, AIRiskLevel.HIGH, True
    if intent == AskAIIntent.SUMMARY:
        return AIIntent.SUMMARIZATION, AIRiskLevel.LOW, False
    return AIIntent.DOCUMENT_QA, AIRiskLevel.MEDIUM, False

HEBREW_STOPWORDS = {
    "איזה", "איזו", "אילו", "מה", "מי", "האם", "איך", "כיצד", "למה", "מדוע", "מתי",
    "היכן", "איפה", "כמה", "של", "את", "על", "עם", "אל", "מ", "ב", "ל", "ה", "ו",
    "זה", "זו", "אלו", "אלה", "הוא", "היא", "הם", "הן", "הזה", "הזאת", "כל", "או", "גם"
}

_HE_PREFIX = re.compile(r"^(?:ו|ה|ב|ל|מ|ש|כ){1,2}(?=[א-ת]{3,})")
# A few domain synonyms: lawyers ask about "tenants" while agreements say "owners", etc.
_KEYWORD_SYNONYMS = (
    {"דיירים", "דייר", "בעלים", "בעלי", "דירות"},
    {"תמורה", "תמורות", "יקבלו", "יקבל", "זכאים", "זכאי", "זכויות"},
    {"תוכנית", "תכנית", "תמל", 'תב"ע', "תבע"},
    {"מספר", "מס"},
)


def _extract_query_keywords(question: str) -> List[str]:
    """Question keywords for lexical matching. Hebrew attaches prefixes (ה/ו/ב/ל/מ/ש/כ) to
    words, so each keyword is also reduced to its stem: "הדיירים" must match "לדיירים"."""
    raw_words = [re.sub(r'[^\wא-ת"]+', '', w) for w in question.split()]
    words = [w for w in raw_words if len(w) >= 2 and w not in HEBREW_STOPWORDS]
    expanded = set()
    for w in words:
        stem = _HE_PREFIX.sub("", w) if len(w) >= 5 else w
        expanded.add(stem)
        for group in _KEYWORD_SYNONYMS:
            if w in group or stem in group:
                expanded.update(group)
    return [w for w in expanded if len(w) >= 2]


def _is_broad_document_question(intent: AskAIIntent, question: str) -> bool:
    normalized = (question or '').lower()
    broad_markers = (
        'analyze', 'analysis', 'summarize', 'summary', 'overview', 'what is this document',
        'main points', 'key points', 'risk', 'risks', 'obligations', 'deadlines',
        '\u05e0\u05ea\u05d7', '\u05e0\u05d9\u05ea\u05d5\u05d7', '\u05e1\u05db\u05dd', '\u05ea\u05e1\u05db\u05dd', '\u05e1\u05d9\u05db\u05d5\u05dd', '\u05ea\u05e7\u05e6\u05d9\u05e8', '\u05e2\u05d9\u05e7\u05e8\u05d9', '\u05de\u05d4 \u05d4\u05de\u05e1\u05de\u05da',
        '\u05e1\u05d9\u05db\u05d5\u05e0\u05d9\u05dd', '\u05d7\u05d5\u05d1\u05d5\u05ea', '\u05d4\u05ea\u05d7\u05d9\u05d9\u05d1\u05d5\u05d9\u05d5\u05ea', '\u05de\u05d5\u05e2\u05d3\u05d9\u05dd', '\u05d3\u05d3\u05dc\u05d9\u05d9\u05e0\u05d9\u05dd',
        # "What does X get / is X entitled to" \u2014 the answer is a list spread across clauses.
        'entitled', 'receive', 'what do', 'what does', 'list all', 'all the',
        '\u05d9\u05e7\u05d1\u05dc', '\u05d6\u05db\u05d0', '\u05ea\u05de\u05d5\u05e8', '\u05d6\u05db\u05d5\u05d9\u05d5\u05ea', '\u05db\u05dc \u05d4', '\u05e4\u05e8\u05d8', '\u05e8\u05e9\u05d9\u05de',
    )
    return intent in {
        AskAIIntent.SUMMARY,
        AskAIIntent.LEGAL_ANALYSIS,
        AskAIIntent.RISK_ANALYSIS,
        AskAIIntent.DEADLINES_OBLIGATIONS,
    } or any(marker in normalized for marker in broad_markers)


async def get_cache(key: str) -> Optional[Dict[str, Any]]:
    if not redis_client:
        return None
    try:
        cached = await asyncio.wait_for(redis_client.get(key), timeout=CACHE_TIMEOUT_SECONDS)
        if cached:
            return json.loads(cached)
    except asyncio.TimeoutError:
        logger.warning("Ask AI cache get timed out; continuing without cache.")
    except Exception as e:
        logger.warning(f"Cache get error: {e}")
    return None

async def set_cache(key: str, value: Dict[str, Any]):
    if not redis_client:
        return
    try:
        await asyncio.wait_for(
            redis_client.setex(key, CACHE_TTL, json.dumps(value)),
            timeout=CACHE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.warning("Ask AI cache set timed out; response returned without cache write.")
    except Exception as e:
        logger.warning(f"Cache set error: {e}")

def generate_cache_key(request: AskAIRequest, org_id: Optional[int]) -> str:
    # Stable hash of request parameters. Bump the version whenever retrieval or prompting
    # changes, so answers produced by the old pipeline are not served from cache.
    req_data = f"v8:{request.question}:{request.case_id}:{request.document_ids}:{request.top_k}:{org_id}"
    return f"rag:query:{hashlib.md5(req_data.encode()).hexdigest()}"


def _quota_http_exception(exc: AIQuotaExceeded) -> HTTPException:
    status_info = exc.status
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "ai_quota_exceeded",
            "limit_name": status_info.limit_name,
            "used": status_info.used,
            "limit": status_info.limit,
            "reset_at": status_info.reset_at.isoformat(),
        },
    )

def _is_hebrew(text: str) -> bool:
    for ch in text:
        if "\u0590" <= ch <= "\u05FF":
            return True
    return False

async def _load_document_brief(
    db: AsyncSession,
    document_ids: List[int],
    organization_id: int,
    case_obj: Optional[Case],
) -> str:
    if not document_ids and not case_obj:
        return ""

    sections: List[str] = []
    if case_obj:
        sections.append(f"Case: {case_obj.title}")
        if case_obj.description:
            sections.append(f"Case description: {case_obj.description}")
        sections.append("")

    if not document_ids:
        return "\n".join(sections).strip()

    # Tenant-scoped: only documents of the caller's organization can enter the prompt.
    docs_res = await db.execute(
        select(Document).where(Document.id.in_(document_ids), Document.organization_id == organization_id)
    )
    documents = {doc.id: doc for doc in docs_res.scalars().all()}
    document_ids = [doc_id for doc_id in document_ids if doc_id in documents]
    if not document_ids:
        return "\n".join(sections).strip()

    summaries_res = await db.execute(select(Summary).where(Summary.document_id.in_(document_ids)))
    summaries = {summary.document_id: summary for summary in summaries_res.scalars().all()}

    metadata_res = await db.execute(
        select(DocumentMetadata).where(DocumentMetadata.document_id.in_(document_ids))
    )
    metadata_by_doc = {metadata.document_id: metadata for metadata in metadata_res.scalars().all()}

    items: List[Dict[str, Any]] = []
    for doc_id in document_ids:
        doc = documents.get(doc_id)
        if not doc:
            continue
        summary = summaries.get(doc_id)
        metadata = metadata_by_doc.get(doc_id)
        items.append({
            "id": doc.id,
            "filename": doc.filename,
            "classification": doc.classification,
            "language": doc.language,
            "page_count": doc.page_count,
            "summary": summary.content if summary else None,
            "parties": summary.parties if summary else None,
            "key_dates": summary.key_dates if summary else None,
            "missing_documents_suggestion": summary.missing_documents_suggestion if summary else None,
            "dates": metadata.dates if metadata else None,
            "entities": metadata.entities if metadata else None,
            "amounts": metadata.amounts if metadata else None,
            "case_numbers": metadata.case_numbers if metadata else None,
            "keywords": metadata.extracted_keywords if metadata else None,
        })

    document_brief = build_document_brief(items)
    if document_brief:
        sections.append(document_brief)
    return "\n".join(sections).strip()

def route_intent_is_legal(intent: AskAIIntent) -> bool:
    return intent in {
        AskAIIntent.LEGAL_ANALYSIS,
        AskAIIntent.RISK_ANALYSIS,
        AskAIIntent.NEXT_STEPS,
        AskAIIntent.DRAFTING_REQUEST,
        AskAIIntent.DEADLINES_OBLIGATIONS,
    }


async def _maybe_rerank(question: str, scored: list, *, keep: int, pool_size: int = 60) -> list:
    """Re-order candidates with a multilingual reranker when one is configured
    (COHERE_RERANK_MODEL). Falls back to the hybrid ranking on any failure."""
    if len(scored) <= 1:
        return scored
    try:
        from app.core.ai_router import ai_router

        reranker = ai_router._get_provider("cohere")  # cached instance
        if not getattr(reranker, "rerank_model", ""):
            return scored
        pool = scored[: min(len(scored), pool_size)]
        order = await reranker.rerank(question, [row[1] or "" for row in pool], top_n=min(keep, len(pool)))
        reranked = [pool[i] for i, _ in order if 0 <= i < len(pool)]
        rest = [row for row in pool if row not in reranked]
        return reranked + rest + scored[len(pool):]
    except Exception as exc:
        logger.warning("Rerank skipped: %s", type(exc).__name__)
        return scored


_MAX_PAGE_LINKS = 5


def _with_page_links(verified: List[Dict[str, Any]], citations_map: Dict[int, set]) -> List[Dict[str, Any]]:
    """Citations to show with an answer. Verified quotes are the evidence; when there are
    any, the other retrieved pages are just context and listing them all (a dozen or more
    with the larger context) only buries the quotes. Without verified quotes, link up to a
    few retrieved pages so the lawyer can still open what the answer was based on."""
    if verified:
        return list(verified)
    links: List[Dict[str, Any]] = []
    for doc_id, pages in citations_map.items():
        for page in sorted(pages) or [None]:
            links.append({"document_id": doc_id, "page": page, "quote": None, "verified": False})
            if len(links) >= _MAX_PAGE_LINKS:
                return links
    return links


def _rank_rows(rows: list, keywords: List[str], *, broad: bool) -> list:
    """Hybrid score: vector similarity + keyword coverage. Returns
    (score, text, document_id, page, chunk_index) best first.

    Early pages only get a boost for broad questions (an overview needs the title and
    recitals); for specific questions it used to crowd out the clauses with the answer."""
    scored = []
    for text_content, doc_id, page, chunk_idx, distance in rows:
        text_content = text_content or ""
        vec_score = max(0.0, 1.0 - (distance if distance is not None else 1.0))
        kw_score = (sum(1 for kw in keywords if kw in text_content) / len(keywords)) if keywords else 0.0
        early = (page and page <= 2) or (chunk_idx is not None and chunk_idx < 2)
        pos_boost = 0.06 if broad and early else 0.0
        scored.append((vec_score * 0.6 + kw_score * 0.4 + pos_boost, text_content, doc_id, page, chunk_idx))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def _budget_select(ranked: list, *, budget: int, min_items: int, max_items: int) -> list:
    """Take the best passages until the character budget is spent (at least ``min_items``)."""
    selected, used, seen = [], 0, set()
    for item in ranked:
        key = (item[2], item[4])
        if key in seen:
            continue
        length = len(item[1] or "")
        if selected and len(selected) >= min_items and used + length > budget:
            continue
        seen.add(key)
        selected.append(item)
        used += length
        if len(selected) >= max_items:
            break
    return selected


def _build_spans(items: list) -> List[Dict[str, Any]]:
    """Merge chunks that are consecutive in the same document into one passage, in reading
    order, so a clause split across two chunks reaches the model whole."""
    ordered = sorted(items, key=lambda x: (x[2], x[4] if x[4] is not None else -1))
    spans: List[Dict[str, Any]] = []
    for _score, text_content, doc_id, page, chunk_idx in ordered:
        last = spans[-1] if spans else None
        if (
            last is not None
            and last["document_id"] == doc_id
            and chunk_idx is not None
            and last["last_index"] is not None
            and chunk_idx == last["last_index"] + 1
        ):
            last["text"] += "\n\n" + (text_content or "")
            last["last_index"] = chunk_idx
            continue
        spans.append({
            "document_id": doc_id,
            "page": page,
            "first_index": chunk_idx,
            "last_index": chunk_idx,
            "text": text_content or "",
        })
    return spans


@dataclass
class _AskContext:
    """Everything the generation step needs after validation, retrieval and prompt building."""
    request_id: Any
    started_at: Any
    cache_key: Any
    timeout_seconds: Any
    intent: Any
    route_intent: Any
    route_risk: Any
    requires_citations: Any
    is_hebrew_question: Any
    lang_hint: Any
    context_str: Any
    document_brief: Any
    system_prompt: Any
    user_content: Any
    sources_by_label: Any
    citations_map: Any


async def _prepare_ask(request: AskAIRequest, db: AsyncSession, current_user: DBUser, org_id: Optional[int]):
    """Validation, retrieval and prompt construction shared by /ask and /ask/stream.
    Returns an AskAIResponse for early answers (cache hit, nothing relevant found)."""
    request_id = uuid.uuid4().hex[:8]
    started_at = time.perf_counter()
    logger.info(
        "AskAI[%s] start user=%s org=%s case=%s docs=%s top_k=%s question_chars=%s",
        request_id,
        current_user.id,
        org_id,
        request.case_id,
        len(request.document_ids or []),
        request.top_k,
        len(request.question or ""),
    )

    # 1. Security & Validation (before any cache lookup)
    from app.core.rate_limit import enforce_rate_limit

    await enforce_rate_limit(
        "ask-ai", str(current_user.id), limit=settings.RATE_LIMIT_ASK_AI_PER_MINUTE, window_seconds=60
    )

    case_obj = None
    if request.case_id:
        case_obj = await db.get(Case, request.case_id)
        deps.verify_resource_access(case_obj, current_user)

    if request.document_ids:
        owned = await db.execute(
            select(Document.id).where(
                Document.id.in_(request.document_ids),
                Document.organization_id == current_user.organization_id,
            )
        )
        if len(set(owned.scalars().all())) != len(set(request.document_ids)):
            raise HTTPException(status_code=404, detail="Document not found")

    cache_key = generate_cache_key(request, org_id)
    cached_res = await get_cache(cache_key)
    if cached_res:
        logger.info("AskAI[%s] cache hit elapsed_ms=%.1f", request_id, (time.perf_counter() - started_at) * 1000)
        return AskAIResponse(**cached_res)

    # 2. Semantic Retrieval
    # Generate embedding for the question
    from app.services.ai_utils import valid_embedding

    timeout_seconds = max(10.0, float(settings.ASK_AI_TIMEOUT_SECONDS or 45))
    try:
        question_vector = await asyncio.wait_for(
            llm_service.generate_embedding(
                request.question,
                db=db,
                organization_id=org_id,
                task_type="embedding.rag_query",
            ),
            timeout=min(timeout_seconds, 15.0),
        )
    except asyncio.TimeoutError:
        logger.warning("AskAI[%s] timed out elapsed_ms=%.1f", request_id, (time.perf_counter() - started_at) * 1000)
        raise HTTPException(
            status_code=504,
            detail="AI Q&A timed out while preparing the question. Please try again.",
        )
    except AIQuotaExceeded as exc:
        raise _quota_http_exception(exc)
    except AIPolicyBlocked:
        raise HTTPException(
            status_code=409,
            detail="Your firm's AI data policy does not allow this question to be sent to the configured AI provider.",
        )
    if not valid_embedding(question_vector):
        raise HTTPException(
            status_code=503,
            detail="AI Q&A is temporarily unavailable (embedding service failed).",
        )

    intent = detect_ask_ai_intent(request.question)
    is_broad_document_question = _is_broad_document_question(intent, request.question)

    # Construct candidate query with pgvector cosine distance
    # We join with Document to ensure org/user isolation
    stmt = (
        select(
            DocumentChunk.text_content,
            DocumentChunk.document_id,
            DocumentChunk.page_number,
            DocumentChunk.chunk_index,
            DocumentChunk.embedding.cosine_distance(question_vector).label("distance")
        )
        .join(Document, Document.id == DocumentChunk.document_id)
    )

    # Security: Organization Isolation
    if org_id is not None:
        stmt = stmt.where(Document.organization_id == org_id)
    else:
        # Independent user: only their own documents
        stmt = stmt.where(Document.uploaded_by_user_id == current_user.id)

    # Filters: Case or Document IDs
    if request.case_id:
        stmt = stmt.where(Document.case_id == request.case_id)
    
    if request.document_ids:
        stmt = stmt.where(Document.id.in_(request.document_ids))

    # Fetch a candidate pool for hybrid ranking
    stmt = stmt.order_by("distance").limit(max(request.top_k * 18, 150))
    from app.services.vector_search import tune_vector_search

    await tune_vector_search(db)
    
    retrieval_started_at = time.perf_counter()
    result = await db.execute(stmt)
    candidate_rows = result.all()
    logger.info(
        "AskAI[%s] vector retrieval rows=%s elapsed_ms=%.1f",
        request_id,
        len(candidate_rows),
        (time.perf_counter() - retrieval_started_at) * 1000,
    )

    anchor_rows = []
    if is_broad_document_question and (request.document_ids or request.case_id):
        anchor_stmt = (
            select(
                DocumentChunk.text_content,
                DocumentChunk.document_id,
                DocumentChunk.page_number,
                DocumentChunk.chunk_index,
            )
            .join(Document, Document.id == DocumentChunk.document_id)
            .order_by(DocumentChunk.document_id, DocumentChunk.page_number, DocumentChunk.chunk_index)
        )
        if org_id is not None:
            anchor_stmt = anchor_stmt.where(Document.organization_id == org_id)
        else:
            anchor_stmt = anchor_stmt.where(Document.uploaded_by_user_id == current_user.id)
        if request.case_id:
            anchor_stmt = anchor_stmt.where(Document.case_id == request.case_id)
        if request.document_ids:
            anchor_stmt = anchor_stmt.where(Document.id.in_(request.document_ids))

        # A few opening chunks (parties, recitals) for overview questions, at a neutral score
        # so they compete with, rather than displace, the passages that match the question.
        anchor_res = await db.execute(anchor_stmt.limit(6))
        anchor_rows = [(row[0], row[1], row[2], row[3], 0.5) for row in anchor_res.all()]
        logger.info("AskAI[%s] anchor rows=%s broad=%s", request_id, len(anchor_rows), is_broad_document_question)

    # Fallback for unchunked documents that only have Document.content populated
    fallback_rows = []
    if not candidate_rows:
        doc_stmt = select(Document.id, Document.content).where(Document.content.isnot(None))
        if org_id is not None:
            doc_stmt = doc_stmt.where(Document.organization_id == org_id)
        else:
            doc_stmt = doc_stmt.where(Document.uploaded_by_user_id == current_user.id)
        if request.case_id:
            doc_stmt = doc_stmt.where(Document.case_id == request.case_id)
        if request.document_ids:
            doc_stmt = doc_stmt.where(Document.id.in_(request.document_ids))
        doc_res = await db.execute(doc_stmt.limit(10))
        for doc_id, full_content in doc_res.all():
            if full_content:
                # Synthetic chunking of full document content
                step = 1200
                for idx, offset in enumerate(range(0, len(full_content), step)):
                    snippet = full_content[offset:offset + step]
                    fallback_rows.append((snippet, doc_id, idx + 1, idx, 0.5))

    rows_to_rank = list(candidate_rows if candidate_rows else fallback_rows)
    if anchor_rows:
        seen_rows = {(row[1], row[2], row[3]) for row in rows_to_rank}
        rows_to_rank.extend(row for row in anchor_rows if (row[1], row[2], row[3]) not in seen_rows)
    if not rows_to_rank:
        return AskAIResponse(
            answer="Not found in documents. I don't have enough context to answer this question.",
            citations=[]
        )

    # Hybrid ranking (vector + prefix-insensitive keywords), then the multilingual reranker.
    keywords = _extract_query_keywords(request.question)
    scored = _rank_rows(rows_to_rank, keywords, broad=is_broad_document_question)
    budget = int(
        (settings.ASK_AI_BROAD_CONTEXT_CHARS if is_broad_document_question else settings.ASK_AI_CONTEXT_CHARS)
        or 30000
    )
    max_items = 40 if is_broad_document_question else 24
    scored = await _maybe_rerank(request.question, scored, keep=max_items)
    # ~70% of the budget for the best passages, the rest for the text around them.
    top_candidates = _budget_select(
        scored, budget=int(budget * 0.7), min_items=max(request.top_k, 6), max_items=max_items
    )

    # Neighbour expansion: a clause or list often continues in the next chunk.
    used = sum(len(item[1] or "") for item in top_candidates)
    have = {(item[2], item[4]) for item in top_candidates}
    wanted: list = []
    for item in top_candidates[:16]:
        if item[4] is None:
            continue
        for neighbour in (item[4] + 1, item[4] - 1):
            key = (item[2], neighbour)
            if neighbour >= 0 and key not in have and key not in wanted:
                wanted.append(key)
    if wanted:
        from sqlalchemy import tuple_

        neighbour_rows = (
            await db.execute(
                select(
                    DocumentChunk.text_content,
                    DocumentChunk.document_id,
                    DocumentChunk.page_number,
                    DocumentChunk.chunk_index,
                )
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(
                    tuple_(DocumentChunk.document_id, DocumentChunk.chunk_index).in_(wanted),
                    Document.organization_id == org_id if org_id is not None
                    else Document.uploaded_by_user_id == current_user.id,
                )
            )
        ).all()
        by_key = {(row[1], row[3]): row for row in neighbour_rows}
        for key in wanted:  # in rank order of the passage they belong to
            row = by_key.get(key)
            if row is None:
                continue
            length = len(row[0] or "")
            if used + length > budget:
                continue
            top_candidates.append((0.0, row[0] or "", row[1], row[2], row[3]))
            have.add(key)
            used += length

    spans = _build_spans(top_candidates)
    logger.info(
        "AskAI[%s] context passages=%s spans=%s chars=%s budget=%s broad=%s",
        request_id, len(top_candidates), len(spans), used, budget, is_broad_document_question,
    )

    # 3. Context Construction
    context_parts = []
    citations_map = {} # document_id -> set(pages)
    sources_by_label: Dict[str, Dict[str, Any]] = {}

    for i, span in enumerate(spans):
        doc_id, page, text_content = span["document_id"], span["page"], span["text"]
        label = f"S{i + 1}"
        sources_by_label[label] = {"document_id": doc_id, "page": page, "text": text_content}
        context_parts.append(format_source(label, text_content, page=page))

        if doc_id not in citations_map:
            citations_map[doc_id] = set()
        if page:
            citations_map[doc_id].add(page)

    if route_intent_is_legal(intent):
        from app.services.legal_citations import retrieve_law

        try:
            for j, law in enumerate(await retrieve_law(db, question_vector), start=1):
                header = f"{law['citation']} §{law['section']}"
                context_parts.append(format_source(f"L{j}", f"[Israeli law — {header}]\n{law['text']}"))
        except Exception as exc:
            logger.warning("AskAI[%s] law retrieval skipped: %s", request_id, type(exc).__name__)

    context_str = "\n\n".join(context_parts)

    # 4. LLM Answer Generation
    is_hebrew_question = _is_hebrew(request.question)
    lang_hint = "You MUST answer in Hebrew." if is_hebrew_question else "You MUST answer in the same language as the user's question."
    route_intent, route_risk, requires_citations = _routing_for_ask_ai_intent(intent)
    document_ids = list(dict.fromkeys(request.document_ids or sorted({item[2] for item in top_candidates})))
    document_brief = await _load_document_brief(db, document_ids, current_user.organization_id, case_obj)
    system_prompt, user_content = build_ask_ai_messages(
        question=request.question,
        sources=context_str,
        document_brief=document_brief,
        intent=intent,
        lang_hint=lang_hint,
    )

    return _AskContext(
        request_id=request_id,
        started_at=started_at,
        cache_key=cache_key,
        timeout_seconds=timeout_seconds,
        intent=intent,
        route_intent=route_intent,
        route_risk=route_risk,
        requires_citations=requires_citations,
        is_hebrew_question=is_hebrew_question,
        lang_hint=lang_hint,
        context_str=context_str,
        document_brief=document_brief,
        system_prompt=system_prompt,
        user_content=user_content,
        sources_by_label=sources_by_label,
        citations_map=citations_map,
    )


@router.post("/ask", response_model=AskAIResponse)
async def ask_ai(
    request: AskAIRequest,
    db: AsyncSession = Depends(deps.get_db),
    current_user: DBUser = Depends(deps.get_current_active_user),
    org_id: Optional[int] = Depends(deps.get_current_org),
):
    """
    Retrieval-Augmented Generation (RAG) endpoint.
    Ask questions about documents or a specific case.
    """
    prepared = await _prepare_ask(request, db, current_user, org_id)
    if isinstance(prepared, AskAIResponse):
        return prepared
    request_id = prepared.request_id
    started_at = prepared.started_at
    cache_key = prepared.cache_key
    timeout_seconds = prepared.timeout_seconds
    intent = prepared.intent
    route_intent = prepared.route_intent
    route_risk = prepared.route_risk
    requires_citations = prepared.requires_citations
    is_hebrew_question = prepared.is_hebrew_question
    lang_hint = prepared.lang_hint
    context_str = prepared.context_str
    document_brief = prepared.document_brief
    system_prompt = prepared.system_prompt
    user_content = prepared.user_content
    sources_by_label = prepared.sources_by_label
    citations_map = prepared.citations_map

    try:
        logger.info(
            "AskAI[%s] generation start intent=%s route_intent=%s risk=%s timeout_s=%.1f context_chars=%s brief_chars=%s",
            request_id,
            intent.value,
            route_intent.value if hasattr(route_intent, "value") else route_intent,
            route_risk.value if hasattr(route_risk, "value") else route_risk,
            timeout_seconds,
            len(context_str),
            len(document_brief),
        )
        generation_started_at = time.perf_counter()
        structured_response = await asyncio.wait_for(
            llm_service.generate_json(
                user_content,
                system=system_prompt,
                db=db,
                organization_id=org_id,
                task_type=f"reader.ask_ai.{intent.value}.json",
                intent=route_intent,
                feature="ask_ai",
                language="he" if is_hebrew_question else "",
                risk_level=route_risk,
                requires_citations=requires_citations,
            ),
            timeout=timeout_seconds,
        )

        verified_citations: List[Dict[str, Any]] = []
        if structured_response:
            verified_citations = verify_citations(structured_response.get("citations"), sources_by_label)
            ai_response = render_ask_ai_answer(structured_response, hebrew=is_hebrew_question)
            logger.info(
                "AskAI[%s] json generation done elapsed_ms=%.1f",
                request_id,
                (time.perf_counter() - generation_started_at) * 1000,
            )
        else:
            fallback_prompt = build_ask_ai_prompt(
                question=request.question,
                retrieved_context=context_str,
                document_brief=document_brief,
                intent=intent,
                lang_hint=lang_hint,
            )
            logger.info("AskAI[%s] json generation empty; trying text fallback", request_id)
            fallback_started_at = time.perf_counter()
            ai_response = await asyncio.wait_for(
                llm_service.generate_text(
                    user_content,
                    system=ASK_AI_SYSTEM_PROMPT + "\n\n" + lang_hint + "\nAnswer in plain text with the sections: " + fallback_prompt.split("RESPONSE FORMAT:", 1)[-1].strip(),
                    db=db,
                    organization_id=org_id,
                    task_type=f"reader.ask_ai.{intent.value}.text",
                    intent=route_intent,
                    feature="ask_ai",
                    language="he" if is_hebrew_question else "",
                    risk_level=route_risk,
                    requires_citations=requires_citations,
                ),
                timeout=min(timeout_seconds, 20.0),
            )
        
            logger.info(
                "AskAI[%s] text fallback done elapsed_ms=%.1f",
                request_id,
                (time.perf_counter() - fallback_started_at) * 1000,
            )

        if not ai_response:
            logger.warning("AskAI[%s] no AI response elapsed_ms=%.1f", request_id, (time.perf_counter() - started_at) * 1000)
            return AskAIResponse(answer="AI service is currently unavailable.", citations=[])
        if not verified_citations:
            # The model gave no usable quotes: point at the source sentences that match the answer.
            verified_citations = attribute_citations(ai_response, sources_by_label)

        # Parse citations from the hit list for the response object
        # In a real production system, we might ask the LLM to return JSON with citations.
        # For now, we provide the citations of the sources we found to be relevant.
        
        # Verified quote-level citations first; then the remaining retrieved sources
        # (unverified) so the lawyer can always open what the answer was based on.
        final_citations = [Citation(**c) for c in _with_page_links(verified_citations, citations_map)]

        from app.services.legal_citations import find_citations, verify_citations as verify_legal

        legal_citations = await verify_legal(db, find_citations(ai_response))
        response_obj = AskAIResponse(
            answer=ai_response,
            citations=final_citations,
            legal_citations=legal_citations,
        )

        # 5. Caching
        await set_cache(cache_key, response_obj.model_dump())

        logger.info(
            "AskAI[%s] success citations=%s elapsed_ms=%.1f",
            request_id,
            len(final_citations),
            (time.perf_counter() - started_at) * 1000,
        )
        return response_obj

    except AIQuotaExceeded as exc:
        raise _quota_http_exception(exc)
    except asyncio.TimeoutError:
        logger.warning("AskAI[%s] timed out elapsed_ms=%.1f", request_id, (time.perf_counter() - started_at) * 1000)
        raise HTTPException(
            status_code=504,
            detail="AI Q&A timed out while generating the answer. Please try again in a moment.",
        )
    except Exception as e:
        logger.exception("AskAI[%s] error elapsed_ms=%.1f: %s", request_id, (time.perf_counter() - started_at) * 1000, e)
        raise HTTPException(status_code=500, detail="Error generating AI answer")


# ── Streaming Ask AI (Server-Sent Events) ─────────────────────────────────
# Models write the marker in several ways: "CITATIONS:", "**CITATIONS:**", "Citations:",
# sometimes without the newline before it. Match all of them at the start of a line.
_CITATIONS_MARKER_RE = re.compile(r"(?:^|\n)[ \t]*[*_#>`\s]*citations[*_`\s]*:", re.IGNORECASE)
# Longest plausible marker; this much of the tail is held back while streaming so a
# half-written marker is never shown to the user.
_MARKER_HOLDBACK = 24
_CITATIONS_REMINDER = (
    "\n\nFormat reminder: after your answer, end with exactly one line that starts with"
    ' CITATIONS: followed by a JSON array such as [{"source": "S1", "quote": "words copied'
    ' verbatim from that source"}]. Use [] if no source supports the answer.'
)


def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _find_citations_marker(full_text: str) -> Optional[re.Match]:
    return _CITATIONS_MARKER_RE.search(full_text)


def _split_citations_tail(full_text: str) -> tuple[str, list]:
    """Separate the answer from the trailing machine-readable citations line."""
    marker = _find_citations_marker(full_text)
    if marker is None:
        return full_text.strip(), []
    answer, tail = full_text[: marker.start()].strip(), full_text[marker.end():].strip()
    try:
        start, end = tail.find("["), tail.rfind("]")
        parsed = json.loads(tail[start : end + 1]) if start >= 0 and end > start else []
    except ValueError:
        parsed = []
    return answer, parsed if isinstance(parsed, list) else []


@router.post("/ask/stream")
async def ask_ai_stream(
    request: AskAIRequest,
    db: AsyncSession = Depends(deps.get_db),
    current_user: DBUser = Depends(deps.get_current_active_user),
    org_id: Optional[int] = Depends(deps.get_current_org),
):
    """Ask AI with progressive output. Events: ``meta``, ``delta``*, then ``done`` (verified
    citations + legal-citation checks) or ``error``. Validation errors are returned as normal
    HTTP errors before the stream starts."""
    from fastapi.responses import StreamingResponse

    from app.db.session import AsyncSessionLocal
    from app.services.legal_citations import find_citations, verify_citations as verify_legal

    prepared = await _prepare_ask(request, db, current_user, org_id)

    async def events():
        if isinstance(prepared, AskAIResponse):
            yield _sse("meta", {"request_id": None, "sources": []})
            yield _sse("done", {**prepared.model_dump(), "ai_generated": True})
            return
        ctx = prepared
        sources = [{"document_id": v["document_id"], "page": v["page"]} for v in ctx.sources_by_label.values()]
        yield _sse("meta", {"request_id": ctx.request_id, "sources": sources})

        system = (
            ASK_AI_SYSTEM_PROMPT
            + f"\n\nLANGUAGE: {ctx.lang_hint}\nQUESTION INTENT: {ctx.intent.value}"
            + "\nFormat the answer in Markdown: a direct answer first, then short headed sections and bullet lists"
            " where they help, with key figures in bold. Use sections such as analysis, risks or next steps only when"
            " the question calls for them. After the answer, output one final line that starts with"
            " 'CITATIONS:' followed by a JSON array like"
            ' [{"source": "S1", "quote": "exact words copied from that source"}].'
        )
        full, emitted = "", 0
        # Own session: request-scoped dependencies may be closed while the body streams.
        async with AsyncSessionLocal() as sdb:
            from app.db.session import bind_tenant

            if org_id:
                await bind_tenant(sdb, org_id)
            try:
                async for delta in llm_service.stream_text(
                    ctx.user_content + _CITATIONS_REMINDER,
                    system=system,
                    db=sdb,
                    organization_id=org_id,
                    task_type=f"reader.ask_ai.{ctx.intent.value}.stream",
                    intent=ctx.route_intent,
                    feature="ask_ai",
                    language="he" if ctx.is_hebrew_question else "",
                    risk_level=ctx.route_risk,
                    requires_citations=ctx.requires_citations,
                ):
                    full += delta
                    marker = _find_citations_marker(full)
                    # Hold back a possible partial marker so the citations line is never shown.
                    visible_end = marker.start() if marker else max(emitted, len(full) - _MARKER_HOLDBACK)
                    if visible_end > emitted:
                        yield _sse("delta", {"text": full[emitted:visible_end]})
                        emitted = visible_end
            except AIQuotaExceeded:
                yield _sse("error", {"detail": "Your firm's AI usage limit has been reached."})
                return
            except AIPolicyBlocked:
                yield _sse("error", {"detail": "Your firm's AI data policy does not allow this question to be sent to the configured AI provider."})
                return
            except Exception as exc:
                logger.warning("AskAI[%s] stream failed: %s", ctx.request_id, type(exc).__name__)
                yield _sse("error", {"detail": "AI service is currently unavailable."})
                return

            answer, raw_citations = _split_citations_tail(full)
            marker = _find_citations_marker(full)
            visible_end = marker.start() if marker else len(full)
            if visible_end > emitted:
                yield _sse("delta", {"text": full[emitted:visible_end]})
            verified = verify_citations(raw_citations, ctx.sources_by_label)
            if not verified:
                # The model skipped or garbled its citations: point at the source sentences
                # that match the answer instead of returning unverified page links only.
                verified = attribute_citations(answer, ctx.sources_by_label)
            citations = _with_page_links(verified, ctx.citations_map)
            legal = await verify_legal(sdb, find_citations(answer))
            payload = {"answer": answer, "citations": citations, "legal_citations": legal, "ai_generated": True}
            await set_cache(ctx.cache_key, AskAIResponse(**payload).model_dump())
            yield _sse("done", payload)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
