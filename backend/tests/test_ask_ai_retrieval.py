"""Ask AI retrieval: enough context, no front-page bias, whole clauses.

Regression coverage for partial answers on a 146-page agreement: "what do the tenants
get?" was answered from 6 short passages, always including pages 1-3 (a fixed early-page
boost), so the clauses with the actual entitlements never reached the model.
"""
from app.api.v1.endpoints.ai import (
    _budget_select,
    _build_spans,
    _extract_query_keywords,
    _is_broad_document_question,
    _rank_rows,
)
from app.services.ask_ai_prompting import detect_ask_ai_intent


def test_hebrew_keywords_match_regardless_of_prefixes_and_synonyms():
    keywords = _extract_query_keywords("מה הדיירים יקבלו?")
    assert "דיירים" in keywords  # "הדיירים" without the ה prefix
    assert "בעלים" in keywords  # agreements say "owners" where lawyers say "tenants"
    text = "לבעלים תוצמד חניה ומחסן"
    assert any(kw in text for kw in keywords)


def test_entitlement_questions_are_treated_as_broad():
    question = "מה הדיירים יקבלו?"
    assert _is_broad_document_question(detect_ask_ai_intent(question), question)
    assert _is_broad_document_question(detect_ask_ai_intent("What are the owners entitled to?"), "What are the owners entitled to?")


def test_early_pages_do_not_outrank_relevant_clauses_for_specific_questions():
    rows = [
        ("שם ההסכם והגדרות כלליות", 1, 1, 0, 0.45),  # title page, similar-ish vector
        ("החברה תשלם לבעלים דמי שכירות בתקופת הבנייה", 1, 40, 80, 0.40),  # the answer
    ]
    ranked = _rank_rows(rows, ["דמי", "שכירות"], broad=False)
    assert ranked[0][4] == 80


def test_budget_select_fills_the_character_budget_with_a_minimum_count():
    ranked = [(1.0 - i / 100, "א" * 2000, 1, i, i) for i in range(50)]
    selected = _budget_select(ranked, budget=21000, min_items=6, max_items=40)
    assert len(selected) == 10  # 10 x 2,000 chars fits a 21,000-char budget; 6 would not
    tiny = _budget_select(ranked, budget=1000, min_items=6, max_items=40)
    assert len(tiny) == 6  # the minimum wins over a too-small budget


def test_verified_quotes_are_not_buried_under_page_links():
    from app.api.v1.endpoints.ai import _with_page_links

    verified = [{"document_id": 1, "page": 4, "quote": "חניה אחת תקנית", "verified": True}]
    pages = {1: {2, 4, 20, 32, 39, 44, 46}}
    assert _with_page_links(verified, pages) == verified
    fallback = _with_page_links([], pages)
    assert len(fallback) == 5 and all(not c["verified"] for c in fallback)


def test_consecutive_chunks_are_merged_into_one_passage_in_reading_order():
    items = [
        (0.9, "סעיף 7.2 המשך", 1, 12, 31),
        (0.8, "סעיף 7.1 התמורה לבעלים:", 1, 12, 30),
        (0.7, "נספח ג' מפרט טכני", 1, 90, 200),
    ]
    spans = _build_spans(items)
    assert len(spans) == 2
    assert spans[0]["text"].startswith("סעיף 7.1") and "7.2" in spans[0]["text"]
    assert (spans[0]["first_index"], spans[0]["last_index"]) == (30, 31)
    assert spans[1]["first_index"] == 200
