"""נט המשפט Connector and Court Filing Copilot.

Net HaMishpat has no public API; the Connector extension works inside the lawyer's own
session and authenticates to LexFlow with a revocable paired token — never court
credentials. These tests cover pairing, sync, case-number routing, court-notification
emails, and the filing record that closes the deadline.
"""
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db.models.case import Case
from app.db.models.case_event import CaseEvent
from app.db.models.court_connector import ConnectorToken, CourtCaseLink
from app.db.models.deadline import Deadline, DeadlineSource, DeadlineStatus, DeadlineType
from app.db.models.document import Document, DocumentProcessingStatus
from app.db.models.user import UserRole
from tests.conftest import auth_headers


async def _paired(client, lawyer):
    code = (await client.post("/v1/connector/netlaw/pairing-code", headers=auth_headers(lawyer))).json()["code"]
    resp = await client.post("/v1/connector/netlaw/pair", json={"code": code, "device_label": "Chrome · office"})
    assert resp.status_code == 200, resp.text
    return {"X-LexFlow-Connector": resp.json()["token"]}, code


async def test_pairing_issues_a_one_time_revocable_token(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    device, code = await _paired(client, lawyer)
    assert device["X-LexFlow-Connector"].startswith("lxc_")

    assert (await client.get("/v1/connector/netlaw/adapter", headers=device)).status_code == 200
    assert (await client.post("/v1/connector/netlaw/pair", json={"code": code})).status_code == 400  # single use
    assert (await client.get("/v1/connector/netlaw/adapter")).status_code == 401
    assert (await client.get("/v1/connector/netlaw/adapter", headers={"X-LexFlow-Connector": "lxc_nope"})).status_code == 401

    token_row = (await db_session.execute(select(ConnectorToken).where(ConnectorToken.organization_id == firm.id))).scalars().one()
    assert token_row.token_hash and device["X-LexFlow-Connector"] not in (token_row.token_hash or "")  # stored hashed
    status = (await client.get("/v1/connector/netlaw/status", headers=auth_headers(lawyer))).json()
    assert status["devices"][0]["device_label"] == "Chrome · office"

    revoke = await client.delete(f"/v1/connector/netlaw/devices/{token_row.id}", headers=auth_headers(lawyer))
    assert revoke.status_code == 200
    assert (await client.get("/v1/connector/netlaw/adapter", headers=device)).status_code == 401


async def test_expired_pairing_code_is_refused(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    code = (await client.post("/v1/connector/netlaw/pairing-code", headers=auth_headers(lawyer))).json()["code"]
    row = (await db_session.execute(select(ConnectorToken).where(ConnectorToken.user_id == lawyer.id))).scalars().one()
    row.pairing_expires_at = datetime.utcnow() - timedelta(minutes=1)
    await db_session.flush()
    assert (await client.post("/v1/connector/netlaw/pair", json={"code": code})).status_code == 400


async def test_sync_links_cases_adds_court_hearings_and_lists_missing_documents(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    case = Case(title="יזמות הצפון נ' אבני דרך", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    db_session.add(CourtCaseLink(organization_id=firm.id, case_id=case.id, case_number='ת"א 34567-08-26', source="manual"))
    await db_session.flush()
    device, _ = await _paired(client, lawyer)

    payload = {"adapter_version": "0.1.0", "cases": [
        {"case_number": 'ת"א 34567-08-26', "court": "בית משפט השלום בתל אביב-יפו",
         "hearings": [{"date": "2027-03-22", "time": "09:30", "description": "קדם משפט", "location": "אולם 304"}],
         "documents": [{"external_id": "NH-1001", "title": "החלטה", "kind": "החלטה", "filed_at": "2026-11-27"}]},
        {"case_number": 'ע"א 1234/26', "court": "בית המשפט המחוזי בחיפה", "documents": []},
    ]}
    first = (await client.post("/v1/connector/netlaw/sync", json=payload, headers=device)).json()
    assert first["linked"] == ['ת"א 34567-08-26'] and first["unlinked"] == ['ע"א 1234/26']
    assert first["hearings_added"] == 1
    assert first["documents_needed"] == [{"external_id": "NH-1001", "case_number": 'ת"א 34567-08-26'}]

    hearing = (await db_session.execute(select(Deadline).where(Deadline.case_id == case.id))).scalars().one()
    assert hearing.deadline_type == DeadlineType.HEARING
    assert hearing.status == DeadlineStatus.CONFIRMED.value and hearing.source == DeadlineSource.COURT.value

    again = (await client.post("/v1/connector/netlaw/sync", json=payload, headers=device)).json()
    assert again["hearings_added"] == 0  # re-sync never duplicates


async def test_case_page_loads_with_court_hearings_and_filed_deadlines(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    case = Case(title="תיק בדיקה", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    when = datetime.utcnow() + timedelta(days=20)
    db_session.add_all([
        Deadline(case_id=case.id, organization_id=firm.id, deadline_date=when, deadline_type=DeadlineType.HEARING,
                 description="קדם משפט", status=DeadlineStatus.CONFIRMED.value, source=DeadlineSource.COURT.value),
        Deadline(case_id=case.id, organization_id=firm.id, deadline_date=when, deadline_type=DeadlineType.RESPONSE,
                 description="תגובה לבקשה", status=DeadlineStatus.CONFIRMED.value, source=DeadlineSource.AI.value,
                 is_completed=True, completed_at=datetime.utcnow()),
    ])
    await db_session.flush()

    resp = await client.get(f"/v1/cases/{case.id}", headers=auth_headers(lawyer))
    assert resp.status_code == 200, resp.text
    sources = sorted((d["source"], d["is_completed"]) for d in resp.json()["deadlines"])
    assert sources == [("ai", True), ("court", False)]


async def test_linked_case_number_routes_new_documents_to_the_case(db_session, make_org, make_user):
    from app.services.case_suggestion import case_suggestion_service

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    case = Case(title="תיק בדיקה", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    db_session.add(CourtCaseLink(organization_id=firm.id, case_id=case.id, case_number='ת"א 34567-08-26', source="manual"))
    await db_session.flush()
    suggestion = await case_suggestion_service.suggest_case(
        db_session, search_text='החלטה בתיק ת"א 34567-08-26: דיון נדחה', org_id=firm.id
    )
    assert suggestion and suggestion.case_id == case.id and suggestion.confidence == "high"


async def test_case_number_saved_without_prefix_matches_the_full_court_form(db_session, make_org, make_user):
    from app.services import court_links

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    case = Case(title="תיק בדיקה", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    db_session.add(CourtCaseLink(organization_id=firm.id, case_id=case.id, case_number="34567-08-26", source="document"))
    await db_session.flush()

    assert await court_links.case_for_numbers(db_session, firm.id, ['ת"א 34567-08-26']) == case.id
    link = await court_links.upsert_link(db_session, firm.id, 'ת"א 34567-08-26', source="connector")
    assert link.case_id == case.id and link.case_number == 'ת"א 34567-08-26'  # upgraded to the full form
    # Same number under a different explicit prefix is another proceeding: never merged.
    assert await court_links.get_link(db_session, firm.id, 'ה"פ 34567-08-26') is None


async def test_court_notification_email_without_attachment_is_kept(client, db_session, make_org, make_user, monkeypatch):
    import hashlib
    import hmac

    from app.api.v1.endpoints import email as email_endpoint
    from app.db.models.email_config import EmailConfig

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    secret = "c" * 64
    db_session.add(EmailConfig(user_id=lawyer.id, organization_id=firm.id, email_address="intake@firm.co.il",
                               provider="inbound", inbound_slug="court-notice-slug", webhook_secret=secret,
                               is_active=True, ingestion_enabled=True))
    await db_session.flush()
    seen = []

    class _Doc:
        id = 1

    async def _fake(db, **kwargs):
        seen.append(kwargs)
        return _Doc()

    monkeypatch.setattr(email_endpoint.email_ingestion_service, "process_attachment", _fake)
    import json

    body = json.dumps({
        "from": "noreply@court.gov.il",
        "subject": 'נט המשפט: ניתנה החלטה בתיק ת"א 34567-08-26',
        "text": 'הודעה: בתיק ת"א 34567-08-26 בבית משפט השלום בתל אביב-יפו ניתנה החלטה. נקבע דיון ליום 22.03.2027.',
    }).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    resp = await client.post("/v1/email/inbound/court-notice-slug", content=body,
                             headers={"content-type": "application/json", "X-Webhook-Signature": signature})
    assert resp.status_code == 200 and resp.json().get("court_notification") is True
    assert seen and seen[0]["allow_text"] is True and seen[0]["filename"].endswith(".txt")
    assert "22.03.2027" in seen[0]["file_bytes"].decode("utf-8")


async def test_ordinary_email_without_attachment_is_still_ignored():
    from app.services.email_ingestion import is_court_notification

    assert not is_court_notification("friend@example.com", "lunch?", "see you at 1pm")
    assert is_court_notification("noreply@court.gov.il", "הודעה", "")
    assert is_court_notification("x@y.com", "עדכון", 'בית משפט השלום בחיפה, ת"א 1234-05-26: נקבע דיון')


# ── Filing services ───────────────────────────────────────────────────────
async def _workflow_ready_to_file(db_session, firm, lawyer):
    from app.core.legal_workflow_constants import CourtBundleStatus, WorkflowStatus
    from app.crud.legal_workflow import legal_workflow_crud
    from app.db.models.legal_workflow import CourtBundle, LegalArtifact
    from app.schemas.legal_workflow import LegalDraftCreate, LegalWorkflowCreate

    case = Case(title="תיק הגשה", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    source = Document(filename="החלטה.pdf", s3_url="storage://local/x", storage_key=f"org/{firm.id}/docs/x/h.pdf",
                      uploaded_by_user_id=lawyer.id, organization_id=firm.id, case_id=case.id,
                      processing_status=DocumentProcessingStatus.COMPLETED)
    db_session.add(source)
    await db_session.flush()
    deadline = Deadline(document_id=source.id, case_id=case.id, organization_id=firm.id,
                        deadline_date=datetime.utcnow() + timedelta(days=20), deadline_type=DeadlineType.FILING,
                        description="הודעה על גישור", status=DeadlineStatus.CONFIRMED.value, source="ai")
    db_session.add(deadline)
    workflow = await legal_workflow_crud.create_workflow(
        db_session, LegalWorkflowCreate(case_id=case.id, source_document_id=source.id,
                                        metadata={"response_type": "notice_to_court", "case_number": 'ת"א 34567-08-26',
                                                  "exhibits": [{"document_id": source.id, "label": "ההחלטה"}]}),
        created_by_user_id=lawyer.id, organization_id=firm.id,
    )
    text = 'בבית משפט השלום\nת"א 34567-08-26\n\n1. העתק ההחלטה מצ"ב ומסומן נספח 1.\n\n____\nדנה כרמי, עו"ד'
    draft = await legal_workflow_crud.create_draft(db_session, workflow, LegalDraftCreate(
        title="הודעה", content_json={"type": "doc", "content": []}, content_text=text, created_by="ai"))
    draft.status = "APPROVED"
    draft.approved_at = datetime.utcnow() - timedelta(minutes=5)
    workflow.active_draft_id = draft.id
    workflow.status = WorkflowStatus.READY_FOR_COURT_SUBMISSION.value
    artifact = LegalArtifact(organization_id=firm.id, case_id=case.id, workflow_id=workflow.id,
                             artifact_type="final_bundle", filename="הודעה.pdf",
                             storage_url=f"storage://local/org/{firm.id}/filings/abc/package.pdf", size_bytes=1000)
    db_session.add(artifact)
    await db_session.flush()
    db_session.add(CourtBundle(organization_id=firm.id, case_id=case.id, workflow_id=workflow.id,
                               status=CourtBundleStatus.READY.value, approved_draft_id=draft.id,
                               final_artifact_id=artifact.id, max_chunk_bytes=30 * 1024 * 1024,
                               manifest={"title": "הודעה לבית המשפט", "case_number": 'ת"א 34567-08-26',
                                         "assembled_at": datetime.utcnow().isoformat(), "total_pages": 4,
                                         "max_volume_bytes": 30 * 1024 * 1024,
                                         "volumes": [{"size_bytes": 1000}], "exhibits": []}))
    await db_session.flush()
    return workflow, deadline, case


async def test_checklist_flags_exhibits_cited_but_not_attached(db_session, make_org, make_user):
    from app.services.court_filing import build_checklist

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    workflow, _, _ = await _workflow_ready_to_file(db_session, firm, lawyer)
    ok = await build_checklist(db_session, workflow)
    assert ok["ready"], ok

    workflow.metadata_json = {**workflow.metadata_json, "exhibits": []}
    await db_session.flush()
    bad = await build_checklist(db_session, workflow)
    refs = next(i for i in bad["items"] if i["key"] == "exhibit_references")
    assert not bad["ready"] and refs["status"] == "error" and refs["params"]["missing"] == [1]


async def test_mark_filed_closes_the_deadline_and_keeps_the_package_in_the_case(db_session, make_org, make_user, monkeypatch):
    from app.core.legal_workflow_constants import WorkflowStatus
    from app.services import court_filing
    from app.services.storage import storage_service

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    workflow, deadline, case = await _workflow_ready_to_file(db_session, firm, lawyer)

    class _Stored:
        def __init__(self, key, size):
            self.key, self.size = key, size

    async def _download(key):
        import tempfile

        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        handle.write(b"%PDF-1.4 filed package")
        handle.close()
        return handle.name

    async def _store(data, *, organization_id, filename, category="docs", content_type=None):
        return _Stored(f"org/{organization_id}/{category}/{uuid.uuid4().hex}/{filename}", len(data))

    monkeypatch.setattr(storage_service, "download_to_temp", _download)
    monkeypatch.setattr(storage_service, "store_bytes", _store)

    filing = await court_filing.mark_filed(db_session, workflow, user_id=lawyer.id, filed_at=None,
                                           reference="NH-2026-778899", notes="", deadline_ids=[deadline.id])
    assert workflow.status == WorkflowStatus.SUBMITTED.value
    assert filing["reference"] == "NH-2026-778899" and filing["deadline_ids"] == [deadline.id]
    await db_session.refresh(deadline)
    assert deadline.is_completed and deadline.completed_at is not None
    assert deadline.status == DeadlineStatus.CONFIRMED.value  # met, not a new review state
    event = (await db_session.execute(select(CaseEvent).where(CaseEvent.case_id == case.id))).scalars().one()
    assert event.event_type == "court_filing" and "NH-2026-778899" in event.description
    filed_doc = await db_session.get(Document, filing["document_id"])
    assert filed_doc.case_id == case.id and filed_doc.ingestion_method == "court_filing"


async def test_exhibit_suggestions_match_the_drafts_references():
    from app.services.court_filing import suggest_exhibits
    from app.services.legal_drafting import extract_exhibit_references

    refs = extract_exhibit_references(
        '3. העתק החלטת בית המשפט מיום 27.11.2026 מצ"ב ומסומן נספח 1.\n'
        '4. העתק מכתב ההתראה מטעם עו"ד גולן מצ"ב ומסומן נספח 2.'
    )
    assert [r["number"] for r in refs] == [1, 2]
    assert refs[0]["description"].startswith("החלטת בית המשפט")

    class _D:
        def __init__(self, id, filename, classification):
            self.id, self.filename, self.classification, self.content = id, filename, classification, ""

    docs = [_D(10, 'מכתב התראה - אבני דרך.docx', "מכתב התראה"), _D(11, 'החלטה ת"א 34567-08-26.pdf', "החלטה")]
    picks = {s["number"]: s["document_id"] for s in suggest_exhibits(refs, docs)}
    assert picks == {1: 11, 2: 10}


async def test_case_page_shows_client_name_and_linked_court_cases(client, db_session, make_org, make_user):
    from app.db.models.client import Client

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    customer = Client(name='יזמות הצפון בע"מ', organization_id=firm.id)
    db_session.add(customer)
    await db_session.flush()
    case = Case(title="תיק בדיקה", created_by_user_id=lawyer.id, organization_id=firm.id, client_id=customer.id)
    db_session.add(case)
    await db_session.flush()
    db_session.add(CourtCaseLink(organization_id=firm.id, case_id=case.id, case_number='ת"א 34567-08-26',
                                 court="בית משפט השלום בתל אביב-יפו", source="connector",
                                 details={"judge": "מיכל אברהם", "status": "פתוח"}))
    await db_session.flush()

    body = (await client.get(f"/v1/cases/{case.id}", headers=auth_headers(lawyer))).json()
    assert body["client_name"] == 'יזמות הצפון בע"מ'
    assert body["court_cases"][0]["case_number"] == 'ת"א 34567-08-26'
    assert body["court_cases"][0]["judge"] == "מיכל אברהם"


async def test_unlinked_court_case_comes_with_a_suggested_case(client, db_session, make_org, make_user):
    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    case = Case(title="יזמות הצפון נ' כרמל ציוד הנדסי", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    db_session.add(CourtCaseLink(organization_id=firm.id, case_number='ת"א 45678-09-26', source="connector",
                                 title='יזמות הצפון בע"מ נ\' כרמל ציוד הנדסי בע"מ'))
    await db_session.flush()

    status = (await client.get("/v1/connector/netlaw/status", headers=auth_headers(lawyer))).json()
    suggested = status["court_cases"][0]["suggested_case"]
    assert suggested and suggested["case_id"] == case.id


async def test_dashboard_lists_filings_waiting_for_the_lawyer(client, db_session, make_org, make_user):
    from app.db.models.legal_workflow import LegalWorkflow

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    case = Case(title="תיק בדיקה", created_by_user_id=lawyer.id, organization_id=firm.id)
    db_session.add(case)
    await db_session.flush()
    for status_value in ("READY_FOR_COURT_SUBMISSION", "IN_HUMAN_REVIEW", "SUBMITTED"):
        db_session.add(LegalWorkflow(case_id=case.id, organization_id=firm.id, created_by_user_id=lawyer.id,
                                     workflow_type="court_response_bundle",
                                     status=status_value, metadata_json={"response_type": "response_to_motion"}))
    await db_session.flush()

    # The workflow routes mount only with LEGAL_WORKFLOWS_ENABLED, so call the endpoint itself.
    from app.api.v1.endpoints.workflows import workflows_needing_attention

    items = await workflows_needing_attention(db=db_session, current_user=lawyer, org_id=firm.id)
    assert sorted(i["action"] for i in items) == ["file", "review"]  # a filed one needs nothing
    assert all(i["case_title"] == "תיק בדיקה" for i in items)
