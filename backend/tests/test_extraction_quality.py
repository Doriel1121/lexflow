"""Quality of rule-based extraction, deadline merging and Ask-AI citation handling.

Regression coverage for real failures seen on a 146-page Hebrew template agreement:
clause numbers ("17.2.11.") and statute years ("תשכ"ה-1961") reported as dates,
sentence fragments reported as parties, ₪2 reported as an amount, the same date
suggested twice as two deadlines, and Ask-AI answers with no verifiable quote.
"""
from datetime import datetime

import pytest
from sqlalchemy import select

from app.db.models.deadline import Deadline, DeadlineSource, DeadlineStatus, DeadlineType
from app.db.models.user import UserRole
from app.services.ask_ai_prompting import _normalize_for_match, attribute_citations, verify_citations
from app.services.document_intelligence import select_chunks_for_analysis
from app.services.document_pipeline import _merge_ai_deadlines
from app.services.israeli_entities import extract_dates, extract_nis_amounts
from app.services.metadata_extraction import metadata_extraction_service
from tests.test_security_regressions import _document

TEMPLATE_TEXT = (
    "17.2.11. מובהר ומוסכם בזאת כי הקבלן יישא באחריות. "
    'לפי סעיף 91 לחוק לשכת עורכי הדין, תשכ"ה-1961. '
    "שנערך ונחתם ביום _____ בחודש _____ בשנת 2019. "
    "סעיף 4.23.1 יחול. "
)


# ── Dates ─────────────────────────────────────────────────────────────────
def test_clause_numbers_statute_years_and_bare_years_are_not_dates():
    assert extract_dates(TEMPLATE_TEXT) == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("יש להגיש עד ליום 15/01/2027.", ["2027-01-15"]),
        ("נקבע ל-05.03.2026 בשעה 10:00", ["2026-03-05"]),  # day first
        ("הדיון יתקיים ב-3 במרץ 2027", ["2027-03-03"]),
        ("ביום 5.3.25 התקבל המכתב", ["2025-03-05"]),  # 2-digit year after a date keyword
        ("Signed on March 4, 2026 and on 7th May 2026", ["2026-03-04", "2026-05-07"]),
        ("ISO 2026-11-02 stays ISO", ["2026-11-02"]),
        ("Dated 01/15/2024", ["2024-01-15"]),  # impossible day-first, so read as US month-first
    ],
)
def test_real_dates_are_extracted_as_iso(text, expected):
    assert extract_dates(text) == expected


def test_impossible_dates_and_unkeyed_two_digit_years_are_rejected():
    assert extract_dates("31.04.2026 ו-30/02/2027 וגם 2026-13-01") == []
    assert extract_dates("ראו 5.3.25 לעיל") == []  # no date keyword: likely a clause number


# ── Entities / amounts / identifiers ─────────────────────────────────────
async def test_fallback_metadata_has_no_sentence_fragments_or_clause_amounts():
    text = TEMPLATE_TEXT + (
        'בין אשטרום קבלנות בע"מ ובין יזמות הצפון בע"מ, ע"י עו"ד יוסי כהן. '
        'סכום של 12,000 ש"ח ו-₪ 2 בהתאם לסעיף 2. מספר 123456789.'
    )
    meta = await metadata_extraction_service.extract_metadata(text, "he")
    assert meta["dates"] == []
    assert 'אשטרום קבלנות בע"מ' in meta["entities"]
    assert 'עו"ד יוסי כהן' in meta["entities"]
    assert "מובהר ומוסכם בזאת" not in " | ".join(meta["entities"])
    assert all(len(e.split()) <= 7 for e in meta["entities"])
    assert meta["amounts"] == ["₪12,000"]
    assert "123456789" not in meta["routing_ids"]


def test_nis_amounts_ignore_tiny_values():
    assert extract_nis_amounts('₪ 2 ו-₪5 וגם 1,500 ש"ח') == [1500.0]


# ── Chunk selection for long documents ───────────────────────────────────
def test_long_documents_keep_opening_closing_and_signal_chunks():
    chunks = [{"index": i, "text": f"סעיף כללי מספר {i}."} for i in range(200)]
    chunks[120]["text"] = "יש לשלם 50,000 ש\"ח עד ליום 15/01/2027, ומועד הדיון ביום 03/03/2027."
    selected = select_chunks_for_analysis(chunks, 40)
    indexes = [c["index"] for c in selected]
    assert len(selected) == 40
    assert indexes == sorted(indexes)
    assert 0 in indexes and 199 in indexes
    assert 120 in indexes


def test_analysis_windows_cover_every_chunk_with_page_ranges():
    from app.services.document_intelligence import build_analysis_windows

    chunks = [{"index": i, "text": "א" * 1500, "page_number": i // 2 + 1} for i in range(245)]
    windows = build_analysis_windows(chunks, 12000)
    assert sum(w["chunk_count"] for w in windows) == 245
    assert all(len(w["text"]) <= 12000 + 2 * 8 for w in windows)
    assert len(windows) == 35  # ~7 chunks per 12k window instead of 245 calls
    assert windows[0]["first_page"] == 1 and windows[-1]["last_page"] == 123
    assert [w["index"] for w in windows] == sorted(w["index"] for w in windows)


async def test_chunked_analysis_reads_the_whole_document_by_default(monkeypatch):
    from app.core.config import settings
    from app.services import document_intelligence as di

    monkeypatch.setattr(settings, "AI_CHUNK_ANALYSIS_MAX_CHUNKS", 0)
    monkeypatch.setattr(settings, "AI_CHUNK_ANALYSIS_WINDOW_CHARS", 12000)

    async def _no_quota(*args, **kwargs):
        return None

    seen_pages: list = []

    async def _fake_chunk(self, text, **kwargs):
        seen_pages.append((kwargs.get("page_number"), kwargs.get("last_page")))
        return {"summary": "ok", "key_dates": [], "parties": []}

    monkeypatch.setattr(di, "enforce_ai_quota", _no_quota)
    monkeypatch.setattr(di.DocumentIntelligenceService, "analyze_chunk", _fake_chunk)

    chunks = [{"index": i, "text": "ב" * 1500, "page_number": i // 2 + 1} for i in range(245)]
    merged = await di.document_intelligence_service.analyze_document_chunked(chunks, "long.pdf", "he")
    assert len(seen_pages) == 35
    assert merged["chunks_analyzed"] == merged["chunks_total"] == 245
    assert not merged.get("chunks_truncated")
    assert seen_pages[-1][1] == 123


def test_sanitize_analysis_cleans_placeholders_role_labels_and_reversed_amounts():
    from app.services.analysis_merge import sanitize_analysis

    cleaned = sanitize_analysis({
        "key_dates": [
            {"date": "NaN-NaN-NaN", "description": "הגשת התב\"ע", "type": "filing"},
            {"date": "2019-00-00", "description": "חתימת ההסכם"},
            {"date": "null", "description": "תוך 30 יום מהצגת התכניות"},
            {"date": None, "description": ""},
            {"date": "2027-01-15", "description": "דיון"},
            {"date": "15/01/2027", "description": "הגשה"},
        ],
        "parties": [
            {"name": "החברה", "role": "יזם"},
            {"name": "החברה/היזם"},
            {"name": "הבעלים"},
            {"name": 'אשטרום קבלנות בע"מ'},
            {"name": "יוסי אומיד"},
            {"name": 'עו"ד יוסי אומיד', "role": "עורך דין"},
        ],
        "financial_terms": [
            {"amount": "005,2", "currency": "₪", "description": "ערבות"},
            {"amount": "50,000", "currency": 'ש"ח'},
            {"amount": "", "currency": "", "description": ""},
            {"amount": None, "description": "דמי שכירות"},
            {"amount": "סכום הערבות", "currency": 'ש"ח', "description": ""},
        ],
    })
    # Only real dates stay in key_dates; undated milestones become obligations.
    assert [d["date"] for d in cleaned["key_dates"]] == ["2027-01-15", "2027-01-15"]
    assert [o["obligation"] for o in cleaned["obligations"]] == [
        'הגשת התב"ע', "חתימת ההסכם", "תוך 30 יום מהצגת התכניות"
    ]
    assert [p["name"] for p in cleaned["parties"]] == ['אשטרום קבלנות בע"מ', 'עו"ד יוסי אומיד']
    assert [t["amount"] for t in cleaned["financial_terms"]] == ["2,500", "50,000", None, None]
    assert cleaned["financial_terms"][-1]["description"] == "סכום הערבות"


def test_only_dates_written_in_the_document_are_kept():
    from app.services.analysis_merge import ground_dates_in_text

    source = "שנערך ונחתם ביום ____ בחודש ____ 2026. והמוכר חתם ביום 29.7.2019 על הסכם פינוי בינוי."
    grounded = ground_dates_in_text({
        "key_dates": [
            {"date": "2026-01-01", "description": "תאריך חתימה משוער"},  # filled-in blank
            {"date": "2019-07-29", "description": "חתימת הסכם פינוי בינוי"},
        ],
    }, source)
    assert [d["date"] for d in grounded["key_dates"]] == ["2019-07-29"]
    assert grounded["obligations"][0]["obligation"] == "תאריך חתימה משוער"


def test_reference_dates_are_not_suggested_as_deadlines():
    """Contract, invoice, letter and decision dates are references, not deadlines; a contract
    date from 2025 used to raise "deadline overdue by 574 days" on a new court decision."""
    from app.services.ai.ner_service import ner_service

    text = (
        "בהתאם להסכם הקבלנות מיום 03.05.2025. חשבונית מספר 1021 מיום 03.09.2026. תל אביב, 24.11.2026. "
        "ניתנה היום, 27.11.2026, בהעדר הצדדים. הנתבעת תגיש כתב הגנה עד ליום 05.01.2027. "
        "דיון קדם משפט יתקיים ביום 22.03.2027 בשעה 09:30. יש לשלם את החוב ולכל המאוחר עד ליום 12.12.2026."
    )
    found = {d["date"].strftime("%Y-%m-%d") for d in ner_service.extract_deadlines(text, language="he")}
    assert found == {"2027-01-05", "2027-03-22", "2026-12-12"}


def test_short_documents_are_analyzed_whole():
    chunks = [{"index": i, "text": "x"} for i in range(5)]
    assert select_chunks_for_analysis(chunks, 40) == chunks


# ── Ask-AI citations ──────────────────────────────────────────────────────
SOURCES = {
    "S1": {
        "document_id": 7,
        "page": 3,
        "text": 'הנתבע ישלם לתובע סך של 12,000 ש"ח תוך 30 ימים ממועד מתן פסק הדין. '
        'ההסכם נחתם בין הצדדים ביום 05.03.2025 במשרדי עו"ד כהן.',
    },
    "S2": {"document_id": 7, "page": 9, "text": "הצדדים מסכימים כי סמכות השיפוט הבלעדית תהיה לבתי המשפט בתל אביב."},
}


def test_quote_matching_ignores_hebrew_punctuation_variants():
    model_quote = "הנתבע ישלם לתובע סך של 12,000 ש״ח תוך 30 ימים"  # gershayim instead of "
    assert _normalize_for_match(model_quote) in _normalize_for_match(SOURCES["S1"]["text"])
    verified = verify_citations([{"source": "S1", "quote": model_quote}], SOURCES)
    assert verified and verified[0]["page"] == 3 and verified[0]["verified"] is True


def test_attribution_points_at_the_supporting_sentence():
    answer = 'על פי המסמך, הנתבע חייב לשלם 12,000 ש"ח תוך 30 ימים.'
    cited = attribute_citations(answer, SOURCES)
    assert cited and cited[0]["page"] == 3
    assert "12,000" in cited[0]["quote"]
    assert cited[0]["quote"] in " ".join(SOURCES["S1"]["text"].split())


def test_attribution_returns_nothing_for_unrelated_answers():
    assert attribute_citations("לא נמצא מידע רלוונטי.", SOURCES) == []


def test_stream_citation_marker_variants_are_split_off():
    from app.api.v1.endpoints.ai import _split_citations_tail

    answer, cites = _split_citations_tail('התשובה.\n\n**CITATIONS:** [{"source": "S1", "quote": "abc defgh"}]')
    assert answer == "התשובה."
    assert cites == [{"source": "S1", "quote": "abc defgh"}]
    assert _split_citations_tail("רק תשובה")[0] == "רק תשובה"


# ── Deadlines: one suggestion per day ─────────────────────────────────────
async def test_ai_deadline_upgrades_ner_suggestion_on_the_same_day(db_session, make_org, make_user):
    org = await make_org("Deadline Firm")
    user = await make_user(org, UserRole.LAWYER)
    doc = await _document(db_session, org, user)
    db_session.add_all([
        Deadline(document_id=doc.id, organization_id=org.id, deadline_date=datetime(2027, 1, 15),
                 deadline_type=DeadlineType.RESPONSE, description="תוך 30 ימים", confidence_score=0.6,
                 status=DeadlineStatus.SUGGESTED.value, source=DeadlineSource.NER.value),
        Deadline(document_id=doc.id, organization_id=org.id, deadline_date=datetime(2027, 2, 1),
                 deadline_type=DeadlineType.HEARING, description="confirmed by lawyer", confidence_score=1.0,
                 status=DeadlineStatus.CONFIRMED.value, source=DeadlineSource.NER.value),
    ])
    await db_session.flush()

    added = await _merge_ai_deadlines(
        db_session,
        document_id=doc.id,
        case_id=None,
        organization_id=org.id,
        key_dates=[
            {"date": "2027-01-15", "type": "filing", "description": "הגשת כתב הגנה", "is_critical_deadline": True},
            {"date": "2027-02-01", "type": "appeal", "description": "should not override", "is_critical_deadline": True},
            {"date": "2027-03-03", "type": "hearing", "description": "דיון מקדמי", "is_critical_deadline": True},
            {"date": "2027-03-03", "type": "filing", "description": "duplicate day", "is_critical_deadline": True},
            {"date": "2019", "type": "other", "description": "bare year", "is_critical_deadline": True},
        ],
    )
    await db_session.flush()

    rows = (await db_session.execute(
        select(Deadline).where(Deadline.document_id == doc.id).order_by(Deadline.deadline_date)
    )).scalars().all()
    assert added == 1
    assert [r.deadline_date.date().isoformat() for r in rows] == ["2027-01-15", "2027-02-01", "2027-03-03"]
    upgraded, confirmed, new = rows
    assert (upgraded.deadline_type, upgraded.description, upgraded.source) == (
        DeadlineType.FILING, "הגשת כתב הגנה", DeadlineSource.AI.value
    )
    assert confirmed.description == "confirmed by lawyer" and confirmed.deadline_type == DeadlineType.HEARING
    assert new.description == "דיון מקדמי"


# ── Embeddings: no cross-model fallback, transient errors can be retried ──
def test_embedding_route_has_no_fallback_provider(monkeypatch):
    from app.core.ai_router import AITask, ai_router
    from app.core.config import settings

    monkeypatch.setattr(settings, "AI_FALLBACK_PROVIDER", "cohere", raising=False)
    provider = ai_router.provider_for(AITask.EMBEDDING)
    assert len(provider._chain) == 1


def _run_embed_task(monkeypatch, *, retries: int, fail_with: Exception):
    from app.workers import document_tasks as dt

    calls: list = []

    async def _fake_batch(document_id, chunk_ids, run_id, *, raise_transient, give_up=False):
        calls.append(give_up)
        if not give_up:
            raise fail_with

    class _Retry(Exception):
        pass

    def _fake_retry(exc=None, countdown=None, **kwargs):
        calls.append(("retry", type(exc).__name__, countdown is not None))
        return _Retry()

    async def _noop():
        return None

    monkeypatch.setattr(dt, "_embed_batch", _fake_batch)
    monkeypatch.setattr(dt.embed_chunk_batch_task, "retry", _fake_retry)
    task = dt.embed_chunk_batch_task
    task.push_request(retries=retries)
    try:
        try:
            task.run(1, [1, 2, 3], "run-1")
        except _Retry:
            pass
    finally:
        task.pop_request()
    return calls


def test_embedding_batch_retries_unexpected_errors_before_the_last_attempt(monkeypatch):
    calls = _run_embed_task(monkeypatch, retries=0, fail_with=RuntimeError("invalid state"))
    assert calls[0] is False
    assert calls[-1] == ("retry", "RuntimeError", True)


def test_embedding_batch_counts_chunks_as_failed_after_the_last_attempt(monkeypatch):
    from app.workers import document_tasks as dt

    calls = _run_embed_task(
        monkeypatch, retries=dt.embed_chunk_batch_task.max_retries, fail_with=RuntimeError("invalid state")
    )
    # The batch is recorded (give_up=True) so the document can still finish, not retried again.
    assert calls == [False, True]


async def test_rate_limited_embedding_batch_raises_when_retry_is_possible(monkeypatch):
    from app.core.ai_provider import AIRateLimited
    from app.services import llm as llm_module

    class _Limited:
        active = True
        name = "fake"

        async def generate_embeddings(self, texts, **kwargs):
            raise AIRateLimited("fake: rate limited")

    monkeypatch.setattr(llm_module.ai_router, "provider_for", lambda *a, **k: _Limited())

    async def _no_quota(*args, **kwargs):
        return None

    async def _passthrough(org_id, provider, texts):
        return texts

    monkeypatch.setattr(llm_module, "enforce_ai_quota", _no_quota)
    monkeypatch.setattr("app.services.ai_policy.prepare_texts", _passthrough)

    with pytest.raises(AIRateLimited):
        await llm_module.llm_service.generate_embeddings(["טקסט"], raise_transient=True)
    assert await llm_module.llm_service.generate_embeddings(["טקסט"]) == [None]
