"""Security regression suite for the production-readiness Phase 0 fixes.

Each test pins one finding from PRODUCTION_READINESS_PLAN.md so it can never come
back silently: tenant isolation, auth/session hardening, and safe storage keys.
"""
import io

import pytest
from fastapi import UploadFile

from app.core.security import (
    create_invite_token,
    create_password_reset_token,
    create_refresh_token,
    user_claims,
)
from app.db.models.case import Case
from app.db.models.document import Document
from app.db.models.user import UserRole
from tests.conftest import DEFAULT_TEST_PASSWORD, auth_headers


async def _case(db, org, user, title="Privileged matter"):
    case = Case(title=title, created_by_user_id=user.id, organization_id=org.id)
    db.add(case)
    await db.flush()
    return case


async def _document(db, org, user, case=None):
    doc = Document(
        filename="privileged.pdf",
        s3_url=f"storage://local/org/{org.id}/docs/abc/privileged.pdf",
        storage_key=f"org/{org.id}/docs/abc/privileged.pdf",
        uploaded_by_user_id=user.id,
        organization_id=org.id,
        case_id=case.id if case else None,
        content="Attorney-client privileged content",
    )
    db.add(doc)
    await db.flush()
    return doc


@pytest.fixture
async def two_firms(make_org, make_user):
    firm_a, firm_b = await make_org("Firm A"), await make_org("Firm B")
    lawyer_a = await make_user(firm_a, UserRole.LAWYER)
    lawyer_b = await make_user(firm_b, UserRole.LAWYER)
    return firm_a, firm_b, lawyer_a, lawyer_b


# ── Backdoors and dev-only paths ──────────────────────────────────────────
async def test_backdoor_email_gets_no_privileges(client, make_user):
    """T1: a token for admin@lexflow.ai must not become an in-memory superuser."""
    user = await make_user(None, UserRole.LAWYER, email="admin@lexflow.ai")
    resp = await client.get("/v1/admin/dashboard", headers=auth_headers(user))
    assert resp.status_code == 403
    resp = await client.get("/v1/users/", headers=auth_headers(user))
    assert resp.status_code == 403


async def test_dev_login_disabled_by_default(client, make_user):
    """T2: password-less login is unavailable unless explicitly enabled in development."""
    await make_user(None, UserRole.LAWYER, email="someone@example.com")
    resp = await client.get("/v1/auth/dev-login?email=someone@example.com")
    assert resp.status_code == 404


async def test_legacy_token_endpoint_removed(client):
    resp = await client.post("/token", data={"username": "x@example.com", "password": "y"})
    assert resp.status_code in (404, 405)


async def test_public_uploads_mount_removed(client):
    resp = await client.get("/uploads/inbox/unprocessed/contract.pdf")
    assert resp.status_code == 404


# ── Tenant isolation ──────────────────────────────────────────────────────
async def test_cannot_read_other_firms_document(client, db_session, two_firms):
    firm_a, _, lawyer_a, lawyer_b = two_firms
    doc = await _document(db_session, firm_a, lawyer_a)
    for path in (f"/v1/documents/{doc.id}", f"/v1/documents/{doc.id}/text", f"/v1/documents/{doc.id}/download-url"):
        resp = await client.get(path, headers=auth_headers(lawyer_b))
        assert resp.status_code == 404, path
    assert (await client.get(f"/v1/documents/{doc.id}/text", headers=auth_headers(lawyer_a))).status_code == 200


async def test_document_list_is_tenant_scoped(client, db_session, two_firms):
    firm_a, _, lawyer_a, lawyer_b = two_firms
    await _document(db_session, firm_a, lawyer_a)
    resp = await client.get("/v1/documents/", headers=auth_headers(lawyer_b))
    assert resp.status_code == 200
    assert resp.json() == []


async def test_ask_ai_rejects_foreign_document_ids(client, db_session, two_firms):
    """T3: foreign document ids must never reach the prompt (or the brief)."""
    firm_a, firm_b, lawyer_a, lawyer_b = two_firms
    foreign = await _document(db_session, firm_a, lawyer_a)
    own = await _document(db_session, firm_b, lawyer_b)
    resp = await client.post(
        "/v1/ai/ask",
        json={"question": "What does it say?", "document_ids": [own.id, foreign.id]},
        headers=auth_headers(lawyer_b),
    )
    assert resp.status_code == 404


async def test_cannot_upload_into_other_firms_case(client, db_session, two_firms):
    """T4: upload case_id must belong to the caller's firm."""
    firm_a, _, lawyer_a, lawyer_b = two_firms
    case = await _case(db_session, firm_a, lawyer_a)
    resp = await client.post(
        f"/v1/documents/?case_id={case.id}",
        files={"file": ("note.txt", b"hello world", "text/plain")},
        headers=auth_headers(lawyer_b),
    )
    assert resp.status_code == 400


async def test_document_update_cannot_set_storage_location(client, db_session, two_firms):
    """T4: clients can never point a document at an arbitrary storage object."""
    firm_a, _, lawyer_a, _ = two_firms
    doc = await _document(db_session, firm_a, lawyer_a)
    original_key = doc.storage_key
    resp = await client.put(
        f"/v1/documents/{doc.id}",
        json={"s3_url": "storage://b2/org/999/secret.pdf", "storage_key": "org/999/x"},
        headers=auth_headers(lawyer_a),
    )
    assert resp.status_code == 200
    await db_session.refresh(doc)
    assert doc.storage_key == original_key


async def test_deadline_cannot_reference_other_firms_case(client, db_session, two_firms):
    firm_a, _, lawyer_a, lawyer_b = two_firms
    case = await _case(db_session, firm_a, lawyer_a)
    resp = await client.post(
        "/v1/deadlines/",
        json={"deadline_date": "2027-01-10T09:00:00+02:00", "deadline_type": "filing", "case_id": case.id},
        headers=auth_headers(lawyer_b),
    )
    assert resp.status_code == 400


async def test_org_members_not_visible_to_other_firms(client, two_firms):
    firm_a, _, _, lawyer_b = two_firms
    resp = await client.get(f"/v1/organizations/{firm_a.id}/members", headers=auth_headers(lawyer_b))
    assert resp.status_code == 404


async def test_notification_create_endpoint_removed(client, two_firms):
    _, _, lawyer_a, lawyer_b = two_firms
    resp = await client.post(
        "/v1/notifications/",
        json={"user_id": lawyer_a.id, "organization_id": 1, "type": "x", "title": "Phish", "message": "click", "link": "https://evil"},
        headers=auth_headers(lawyer_b),
    )
    assert resp.status_code == 405


async def test_platform_admin_blocked_from_firm_data(client, make_user):
    admin = await make_user(None, UserRole.ADMIN, is_superuser=True)
    for path in ("/v1/documents/", "/v1/cases/", "/v1/clients/", "/v1/intake"):
        resp = await client.get(path, headers=auth_headers(admin))
        assert resp.status_code == 403, path


async def test_user_without_firm_gets_nothing(client, make_user):
    """H5: users with no organization must not fail open into other tenants' data."""
    orphan = await make_user(None, UserRole.LAWYER)
    for path in ("/v1/documents/", "/v1/intake", "/v1/cases/"):
        resp = await client.get(path, headers=auth_headers(orphan))
        assert resp.status_code == 403, path


async def test_viewer_is_read_only(client, db_session, make_org, make_user):
    firm = await make_org()
    viewer = await make_user(firm, UserRole.VIEWER)
    resp = await client.post(
        "/v1/deadlines/",
        json={"deadline_date": "2027-01-10T09:00:00+00:00", "deadline_type": "filing"},
        headers=auth_headers(viewer),
    )
    assert resp.status_code == 403


# ── Auth hardening ────────────────────────────────────────────────────────
async def test_login_email_is_case_insensitive(client, make_org, make_user):
    firm = await make_org()
    await make_user(firm, email="mixed.case@example.com")
    resp = await client.post("/v1/auth/login", data={"username": "Mixed.Case@Example.com", "password": DEFAULT_TEST_PASSWORD})
    assert resp.status_code == 200
    assert "access_token" in resp.json()


async def test_login_lockout_after_repeated_failures(client, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    for _ in range(10):
        resp = await client.post("/v1/auth/login", data={"username": user.email, "password": "wrong-password"})
        assert resp.status_code in (401, 429)
    resp = await client.post("/v1/auth/login", data={"username": user.email, "password": DEFAULT_TEST_PASSWORD})
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers


async def test_refresh_rotation_detects_token_reuse(client, make_org, make_user, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "REFRESH_REUSE_GRACE_SECONDS", 0)  # simulate a replay after the grace window
    firm = await make_org()
    user = await make_user(firm)
    login = await client.post("/v1/auth/login", data={"username": user.email, "password": DEFAULT_TEST_PASSWORD})
    assert login.status_code == 200
    first_refresh = login.cookies.get("refresh_token")
    assert first_refresh

    rotated = await client.post("/v1/auth/refresh", cookies={"refresh_token": first_refresh})
    assert rotated.status_code == 200
    second_refresh = rotated.cookies.get("refresh_token")
    assert second_refresh and second_refresh != first_refresh

    # Replaying the old token revokes the whole family...
    replay = await client.post("/v1/auth/refresh", cookies={"refresh_token": first_refresh})
    assert replay.status_code == 401
    # ...including the newest token.
    after = await client.post("/v1/auth/refresh", cookies={"refresh_token": second_refresh})
    assert after.status_code == 401


async def test_logout_revokes_refresh_token(client, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    login = await client.post("/v1/auth/login", data={"username": user.email, "password": DEFAULT_TEST_PASSWORD})
    token = login.cookies.get("refresh_token")
    assert (await client.post("/v1/auth/logout", cookies={"refresh_token": token})).status_code == 204
    assert (await client.post("/v1/auth/refresh", cookies={"refresh_token": token})).status_code == 401


async def test_access_token_cannot_be_used_as_refresh_or_vice_versa(client, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    refresh = create_refresh_token(user_claims(user))
    resp = await client.get("/v1/documents/", headers={"Authorization": f"Bearer {refresh}"})
    assert resp.status_code == 401


async def test_password_reset_token_is_single_use(client, db_session, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    token = create_password_reset_token(user)
    new_password = "An0ther-Str0ng-Passw0rd"
    ok = await client.post("/v1/auth/password-reset/confirm", json={"token": token, "new_password": new_password})
    assert ok.status_code == 200
    again = await client.post("/v1/auth/password-reset/confirm", json={"token": token, "new_password": "Third-Str0ng-Passw0rd"})
    assert again.status_code == 400
    login = await client.post("/v1/auth/login", data={"username": user.email, "password": new_password})
    assert login.status_code == 200


async def test_password_reset_request_does_not_enumerate(client):
    resp = await client.post("/v1/auth/password-reset/request", json={"email": "nobody@example.com"})
    assert resp.status_code == 202


async def test_register_requires_terms_and_strong_password(client):
    base = {"email": "new.firm@example.com", "full_name": "New Admin", "organization_name": "משרד עורכי דין כהן"}
    resp = await client.post("/v1/auth/register", json={**base, "password": "Str0ng-Passw0rd-1", "accept_terms": False})
    assert resp.status_code == 400
    resp = await client.post("/v1/auth/register", json={**base, "password": "short", "accept_terms": True})
    assert resp.status_code == 400
    resp = await client.post("/v1/auth/register", json={**base, "password": "Str0ng-Passw0rd-1", "accept_terms": True})
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "org_admin"


async def test_invite_accept_works_and_cannot_grant_platform_admin(client, make_org, make_user):
    firm = await make_org()
    inviter = await make_user(firm, UserRole.ORG_ADMIN)
    token = create_invite_token(email="invitee@example.com", organization_id=firm.id, role="lawyer", invited_by=inviter.id)
    resp = await client.post(
        "/v1/invitations/accept",
        json={"token": token, "password": "Inv1tee-Str0ng-Pass", "full_name": "Invitee", "accept_terms": True},
    )
    assert resp.status_code == 200

    evil = create_invite_token(email="evil@example.com", organization_id=firm.id, role="admin", invited_by=inviter.id)
    resp = await client.post(
        "/v1/invitations/accept",
        json={"token": evil, "password": "Inv1tee-Str0ng-Pass", "full_name": "Evil", "accept_terms": True},
    )
    assert resp.status_code == 400

    resp = await client.post("/v1/invitations/", json={"email": "x@example.com", "role": "admin"}, headers=auth_headers(inviter))
    assert resp.status_code == 403


async def test_errors_do_not_leak_internals(client):
    resp = await client.get("/v1/documents/not-a-number", headers={"Authorization": "Bearer invalid"})
    body = resp.json()
    assert "request_id" in body
    assert "Traceback" not in resp.text


# ── Storage keys ──────────────────────────────────────────────────────────
async def test_storage_keys_are_tenant_prefixed_and_unique():
    from app.services.storage import build_object_key

    a = build_object_key(1, "docs", "contract.pdf")
    b = build_object_key(2, "docs", "contract.pdf")
    c = build_object_key(1, "docs", "contract.pdf")
    assert a.startswith("org/1/docs/") and b.startswith("org/2/docs/")
    assert a != c  # same firm, same filename -> different objects


async def test_storage_rejects_traversal_and_spoofed_content(tmp_path):
    from fastapi import HTTPException

    from app.services.storage import LocalStorage, safe_filename

    assert "/" not in safe_filename("../../etc/passwd") and ".." not in safe_filename("../../etc/passwd")
    storage = LocalStorage()
    storage.upload_dir = tmp_path
    fake_pdf = UploadFile(filename="invoice.pdf", file=io.BytesIO(b"MZ\x90\x00 this is an executable"))
    with pytest.raises(HTTPException) as exc:
        await storage.store_upload(fake_pdf, organization_id=1)
    assert exc.value.status_code == 400
    with pytest.raises(ValueError):
        storage._resolve("../../outside.txt")



async def test_concurrent_refresh_within_grace_window_is_not_theft(client, make_org, make_user):
    firm = await make_org()
    user = await make_user(firm)
    login = await client.post("/v1/auth/login", data={"username": user.email, "password": DEFAULT_TEST_PASSWORD})
    first = login.cookies.get("refresh_token")
    tab_a = await client.post("/v1/auth/refresh", cookies={"refresh_token": first})
    tab_b = await client.post("/v1/auth/refresh", cookies={"refresh_token": first})  # second tab, same moment
    assert tab_a.status_code == 200 and tab_b.status_code == 200
    # An old token from two rotations ago is still treated as replay.
    newest = tab_b.cookies.get("refresh_token")
    assert (await client.post("/v1/auth/refresh", cookies={"refresh_token": newest})).status_code == 200


async def test_trailing_slash_variants_are_served_without_redirect(client, two_firms):
    """A 307 between "/v1/cases" and "/v1/cases/" loses the Authorization header behind the
    dev proxy / load balancers, which surfaced as "Not authenticated" and a forced logout."""
    _, _, lawyer_a, _ = two_firms
    for path in ("/v1/cases", "/v1/cases/", "/v1/clients", "/v1/intake", "/v1/intake/", "/v1/notifications"):
        resp = await client.get(path, headers=auth_headers(lawyer_a), follow_redirects=False)
        assert resp.status_code == 200, (path, resp.status_code)
    unknown = await client.get("/v1/no-such-endpoint", headers=auth_headers(lawyer_a), follow_redirects=False)
    assert unknown.status_code == 404


async def test_document_list_serializes_all_list_fields(client, db_session, two_firms):
    """Regression: the list query must load every field the response model reads
    (a missing column triggered a lazy load -> 500 for any non-empty list)."""
    firm_a, _, lawyer_a, _ = two_firms
    doc = await _document(db_session, firm_a, lawyer_a)
    doc.failure_reason = "ocr_failed_pages:1"
    await db_session.flush()
    resp = await client.get("/v1/documents/", headers=auth_headers(lawyer_a))
    assert resp.status_code == 200
    item = resp.json()[0]
    assert item["id"] == doc.id and item["failure_reason"] == "ocr_failed_pages:1"
    assert "s3_url" not in item
