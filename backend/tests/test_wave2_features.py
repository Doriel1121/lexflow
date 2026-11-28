"""MFA, SSO identity rules, AI data policy, quotas, Israeli entities, legal citations,
streaming Ask AI, row-level security, fairness and vector-search tuning."""
import json
from datetime import datetime

import pytest
from sqlalchemy import text

from app.core import mfa
from app.db.models.document import Document
from app.db.models.user import UserRole
from tests.conftest import DEFAULT_TEST_PASSWORD, auth_headers


# ── MFA ───────────────────────────────────────────────────────────────────
async def _enable_mfa(db, user) -> list[str]:
    secret = mfa.generate_secret()
    codes = mfa.generate_recovery_codes()
    user.mfa_secret, user.mfa_enabled = secret, True
    user.mfa_recovery_codes = [mfa.hash_recovery_code(c) for c in codes]
    await db.flush()
    return codes


def test_totp_matches_rfc6238_reference_vector():
    # RFC 6238 Appendix B, SHA1, T=59 → 94287082 (8 digits); we use the last 6.
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32("12345678901234567890")
    assert mfa.hotp(secret, 59 // 30) == "287082"
    assert mfa.verify_totp(secret, "287082", at=59) == 1
    assert mfa.verify_totp(secret, "000000", at=59) is None


async def test_login_with_mfa_requires_second_factor_and_blocks_replay(client, db_session, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    await _enable_mfa(db_session, user)

    login = await client.post("/v1/auth/login", data={"username": user.email, "password": DEFAULT_TEST_PASSWORD})
    body = login.json()
    assert login.status_code == 200 and body["mfa_required"] is True
    assert "access_token" not in body and not login.cookies.get("refresh_token")

    code = mfa.hotp(user.mfa_secret, mfa.current_step())
    ok = await client.post("/v1/auth/mfa/verify", json={"mfa_token": body["mfa_token"], "code": code})
    assert ok.status_code == 200 and "access_token" in ok.json()

    replay = await client.post("/v1/auth/mfa/verify", json={"mfa_token": body["mfa_token"], "code": code})
    assert replay.status_code == 422


async def test_recovery_code_works_exactly_once(client, db_session, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    codes = await _enable_mfa(db_session, user)
    token = (await client.post("/v1/auth/login", data={"username": user.email, "password": DEFAULT_TEST_PASSWORD})).json()["mfa_token"]
    assert (await client.post("/v1/auth/mfa/verify", json={"mfa_token": token, "code": codes[0].upper()})).status_code == 200
    assert (await client.post("/v1/auth/mfa/verify", json={"mfa_token": token, "code": codes[0]})).status_code == 422


async def test_enrollment_flow(client, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    setup = await client.post("/v1/auth/mfa/setup", headers=auth_headers(user))
    assert setup.status_code == 200 and setup.json()["otpauth_uri"].startswith("otpauth://totp/LexFlow")
    assert "<svg" in setup.json()["qr_svg"]
    code = mfa.hotp(setup.json()["secret"], mfa.current_step())
    enabled = await client.post("/v1/auth/mfa/enable", json={"code": code}, headers=auth_headers(user))
    assert enabled.status_code == 200 and len(enabled.json()["recovery_codes"]) == 10
    status = (await client.get("/v1/auth/mfa/status", headers=auth_headers(user))).json()
    assert status == {"enabled": True, "required_by_org": False, "recovery_codes_remaining": 10}


async def test_firm_can_require_mfa(client, db_session, make_org, make_user):
    from app.core.dependencies import invalidate_org_policy_cache

    firm = await make_org()
    admin = await make_user(firm, UserRole.ORG_ADMIN)
    lawyer = await make_user(firm, UserRole.LAWYER)
    # An admin without MFA cannot lock everyone else into it.
    refused = await client.patch(f"/v1/organizations/{firm.id}/security", json={"require_mfa": True}, headers=auth_headers(admin))
    assert refused.status_code == 400
    await _enable_mfa(db_session, admin)
    ok = await client.patch(f"/v1/organizations/{firm.id}/security", json={"require_mfa": True}, headers=auth_headers(admin))
    assert ok.status_code == 200
    invalidate_org_policy_cache(firm.id)
    blocked = await client.get("/v1/documents/", headers=auth_headers(lawyer))
    assert blocked.status_code == 403 and blocked.json()["detail"] == "MFA_SETUP_REQUIRED"
    assert (await client.get("/v1/documents/", headers=auth_headers(admin))).status_code == 200


# ── SSO identity rules ────────────────────────────────────────────────────
async def test_sso_providers_and_state_validation(client):
    assert (await client.get("/v1/auth/providers")).json() == {"google": False, "microsoft": False}
    resp = await client.get("/v1/auth/callback/microsoft?code=x&state=forged", follow_redirects=False)
    assert resp.status_code in (302, 307) and "error=invalid_state" in resp.headers["location"]


async def test_microsoft_login_never_links_by_unverified_email(client, make_org, make_user, monkeypatch):
    from app.api.v1.endpoints import auth_sso
    from app.core.security import create_oauth_state

    firm = await make_org()
    await make_user(firm, email="victim@firm.co.il")
    monkeypatch.setattr(auth_sso.ProviderConfig, "configured", property(lambda self: True))

    async def fake_exchange(cfg, code):  # attacker controls the email claim of their own tenant
        return {"subject": "evil-tenant:evil-oid", "email": "victim@firm.co.il", "email_verified": False, "name": "x"}

    monkeypatch.setattr(auth_sso, "_exchange_code", fake_exchange)
    nonce, state = create_oauth_state(provider="microsoft", mode="login")
    resp = await client.get(
        f"/v1/auth/callback/microsoft?code=c&state={nonce}", cookies={"oauth_state": state}, follow_redirects=False
    )
    assert "error=no_linked_account" in resp.headers["location"]
    assert not resp.cookies.get("refresh_token")


async def test_linked_identity_signs_in(client, db_session, make_org, make_user, monkeypatch):
    from app.api.v1.endpoints import auth_sso
    from app.core.security import create_oauth_state
    from app.db.models.identity import UserIdentity

    firm = await make_org()
    user = await make_user(firm)
    db_session.add(UserIdentity(user_id=user.id, provider="microsoft", subject="tid:oid", email=user.email))
    await db_session.flush()
    monkeypatch.setattr(auth_sso.ProviderConfig, "configured", property(lambda self: True))

    async def fake_exchange(cfg, code):
        return {"subject": "tid:oid", "email": "different@corp.com", "email_verified": False, "name": "x"}

    monkeypatch.setattr(auth_sso, "_exchange_code", fake_exchange)
    nonce, state = create_oauth_state(provider="microsoft", mode="login")
    resp = await client.get(
        f"/v1/auth/callback/microsoft?code=c&state={nonce}", cookies={"oauth_state": state}, follow_redirects=False
    )
    assert resp.headers["location"].endswith("/auth/callback")
    assert resp.cookies.get("refresh_token")


# ── AI data policy ────────────────────────────────────────────────────────
def test_redaction_masks_identifiers_but_not_amounts():
    from app.services.ai_policy import redact

    text = (
        "המבקש ת.ז. 123456782, טלפון 052-1234567, דוא\"ל a.cohen@example.co.il, "
        "כרטיס 4111 1111 1111 1111, חשבון מס' 12-345-678901, IBAN IL62 0108 0000 0009 9999 999. "
        "סכום התביעה 125,000 ש\"ח ותיק 123456789."
    )
    out = redact(text)
    for secret in ("123456782", "052-1234567", "a.cohen@example.co.il", "4111 1111 1111 1111", "12-345-678901"):
        assert secret not in out
    assert "[ID]" in out and "[PHONE]" in out and "[EMAIL]" in out and "[CARD]" in out and "[ACCOUNT]" in out
    assert "125,000" in out  # amounts are legal substance, not PII
    assert "123456789" in out  # fails the ID check digit -> not treated as an ID


async def test_self_hosted_only_policy_blocks_external_providers(monkeypatch):
    from app.services import ai_policy

    async def policy(_org):
        return "self_hosted_only"

    monkeypatch.setattr(ai_policy, "get_policy", policy)

    class P:
        def __init__(self, name):
            self.name = name

    with pytest.raises(ai_policy.AIPolicyBlocked):
        await ai_policy.prepare_text(1, P("gemini"), "secret")
    assert await ai_policy.prepare_text(1, P("openai_compatible"), "secret") == "secret"


# ── Quotas ────────────────────────────────────────────────────────────────
async def test_daily_quota_is_enforced_atomically(db_session, make_org):
    from app.services.ai_quota import AIQuotaExceeded, enforce_ai_quota

    firm = await make_org()
    firm.ai_daily_call_limit = 3
    await db_session.flush()
    ok = blocked = 0
    for _ in range(6):
        try:
            await enforce_ai_quota(db_session, organization_id=firm.id, task_type="reader.x", input_chars=10)
            ok += 1
        except AIQuotaExceeded:
            blocked += 1
    assert (ok, blocked) == (3, 3)


# ── Israeli entities ──────────────────────────────────────────────────────
def test_israeli_dates_are_day_first_and_iso_stays_iso():
    from app.services.israeli_entities import parse_legal_date

    assert parse_legal_date("05/03/2025") == datetime(2025, 3, 5)
    assert parse_legal_date("2025-03-05") == datetime(2025, 3, 5)
    assert parse_legal_date("15 בינואר 2024").date() == datetime(2024, 1, 15).date()


def test_israeli_identifiers():
    from app.services.israeli_entities import extract_all

    text = 'ת"ז 123456782; ח.פ. 51-234567-8; בע"א 1234/20 ובת"א 12345-06-23; הסכום ₪ 12,500 ועוד 3,000 ש"ח'
    found = extract_all(text)
    assert found["israeli_ids"] == ["123456782"]
    assert found["companies"][0]["number"] == "512345678"
    assert 'ע"א 1234/20' in found["case_numbers"] and 'ת"א 12345-06-23' in found["case_numbers"]
    assert found["amounts_nis"] == [12500.0, 3000.0]


# ── Legal citations ───────────────────────────────────────────────────────
async def test_legal_citations_verified_only_against_corpus(db_session):
    from app.db.models.legal_source import LegalSource
    from app.services.legal_citations import find_citations, normalize_citation, verify_citations

    answer = 'לפי חוק החוזים (חלק כללי), התשל"ג-1973 ובהתאם לע"א 1234/20, ...'
    citations = find_citations(answer)
    kinds = sorted(c["kind"] for c in citations)
    assert kinds == ["case", "statute"]
    assert all(not c["verified"] for c in await verify_citations(db_session, citations))

    title = 'חוק החוזים (חלק כללי), התשל"ג-1973'
    db_session.add(LegalSource(source_type="statute", title=title, citation=title, normalized_citation=normalize_citation(title)))
    await db_session.flush()
    verified = {c["kind"]: c["verified"] for c in await verify_citations(db_session, citations)}
    assert verified == {"statute": True, "case": False}


# ── Streaming Ask AI ──────────────────────────────────────────────────────
async def test_ask_ai_stream_hides_citation_line_and_verifies_quotes(client, make_org, make_user, monkeypatch):
    from app.api.v1.endpoints import ai as ai_module
    from app.services.ask_ai_prompting import AskAIIntent

    firm = await make_org()
    lawyer = await make_user(firm)
    source_text = "The tenant shall pay 12,000 NIS monthly plus VAT."

    async def fake_prepare(request, db, current_user, org_id):
        return ai_module._AskContext(
            request_id="t1", started_at=0.0, cache_key="k-test", timeout_seconds=30,
            intent=AskAIIntent.FACT_LOOKUP, route_intent="document_qa", route_risk="medium",
            requires_citations=False, is_hebrew_question=False, lang_hint="Answer in English.",
            context_str="", document_brief="", system_prompt="", user_content="q",
            sources_by_label={"S1": {"document_id": 7, "page": 2, "text": source_text}}, citations_map={7: {2}},
        )

    async def fake_stream(prompt, **kwargs):
        for piece in ["The rent is ", "12,000 NIS per month.", "\nCITA", 'TIONS: [{"source": "S1", "quote": "pay 12,000 NIS monthly"}]']:
            yield piece

    monkeypatch.setattr(ai_module, "_prepare_ask", fake_prepare)
    monkeypatch.setattr(ai_module.llm_service, "stream_text", fake_stream)
    resp = await client.post("/v1/ai/ask/stream", json={"question": "What is the rent?"}, headers=auth_headers(lawyer))
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")

    events = []
    for frame in resp.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in frame.split("\n") if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    streamed = "".join(d["text"] for e, d in events if e == "delta")
    assert "CITATIONS" not in streamed and streamed.startswith("The rent is 12,000 NIS")
    done = [d for e, d in events if e == "done"][0]
    assert done["citations"][0] == {"document_id": 7, "page": 2, "quote": "pay 12,000 NIS monthly", "verified": True}
    assert done["ai_generated"] is True


# ── Row-level security ────────────────────────────────────────────────────
async def test_row_level_security_policies_isolate_tenants(db_session, make_org, make_user):
    from app.db.rls import enable_statements

    firm_a, firm_b = await make_org("A"), await make_org("B")
    user_a, user_b = await make_user(firm_a), await make_user(firm_b)
    for org, user in ((firm_a, user_a), (firm_b, user_b)):
        db_session.add(Document(filename="x.pdf", s3_url="storage://local/x", uploaded_by_user_id=user.id, organization_id=org.id))
    await db_session.flush()
    for statement in enable_statements():  # test DB is built from models; apply policies here
        await db_session.execute(text(statement))
    # Superusers / BYPASSRLS roles skip RLS, so act as an ordinary application role.
    role = f"rls_app_{firm_a.id}"
    await db_session.execute(text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    await db_session.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    await db_session.execute(text(f"GRANT SELECT, INSERT ON documents TO {role}"))
    await db_session.execute(text(f"GRANT USAGE ON SEQUENCE documents_id_seq TO {role}"))
    await db_session.execute(text(f"SET LOCAL ROLE {role}"))

    async def visible_orgs():
        rows = await db_session.execute(text("SELECT DISTINCT organization_id FROM documents WHERE organization_id IN (:a, :b)"), {"a": firm_a.id, "b": firm_b.id})
        return {r[0] for r in rows.all()}

    assert await visible_orgs() == {firm_a.id, firm_b.id}  # no tenant context: trusted code sees all
    await db_session.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(firm_a.id)})
    assert await visible_orgs() == {firm_a.id}
    with pytest.raises(Exception):  # WITH CHECK: cannot write another firm's rows
        await db_session.execute(
            text("INSERT INTO documents (filename, s3_url, uploaded_by_user_id, organization_id, processing_attempts) VALUES ('y', 'z', :u, :o, 0)"),
            {"u": user_b.id, "o": firm_b.id},
        )


# ── Fairness & vector search ──────────────────────────────────────────────
async def test_upload_rejected_when_firm_backlog_is_full(client, db_session, make_org, make_user, monkeypatch):
    from app.core.config import settings

    firm = await make_org()
    lawyer = await make_user(firm)
    monkeypatch.setattr(settings, "ORG_MAX_DOCUMENT_BACKLOG", 2)
    for _ in range(2):
        db_session.add(Document(filename="p.pdf", s3_url="storage://local/p", uploaded_by_user_id=lawyer.id, organization_id=firm.id))
    await db_session.flush()
    resp = await client.post("/v1/documents/", files={"file": ("a.txt", b"hello there", "text/plain")}, headers=auth_headers(lawyer))
    assert resp.status_code == 429 and resp.headers.get("Retry-After")


async def test_vector_search_tuning_applies_iterative_scan(db_session):
    from app.services import vector_search

    vector_search._PGVECTOR_VERSION = None
    await vector_search.tune_vector_search(db_session, ef_search=120)
    version = await vector_search._pgvector_version(db_session)
    assert (await db_session.execute(text("SHOW hnsw.ef_search"))).scalar() == "120"
    if version >= (0, 8):
        assert (await db_session.execute(text("SHOW hnsw.iterative_scan"))).scalar() == "relaxed_order"
