"""Inbound email intake: per-firm config management and webhook authentication.

(The old mock-IMAP sync flow was removed; ingestion is webhook-based.)
"""
import hashlib
import hmac

from httpx import AsyncClient

from app.db.models.user import UserRole
from tests.conftest import auth_headers


async def test_get_email_accounts_unauth(client: AsyncClient):
    response = await client.get("/v1/email/")
    assert response.status_code == 401


async def test_email_config_lifecycle_is_tenant_scoped(client: AsyncClient, make_org, make_user):
    firm_a, firm_b = await make_org("A"), await make_org("B")
    lawyer_a = await make_user(firm_a, UserRole.LAWYER)
    lawyer_b = await make_user(firm_b, UserRole.LAWYER)

    created = await client.post("/v1/email/", json={"email_address": "intake@firm-a.co.il"}, headers=auth_headers(lawyer_a))
    assert created.status_code == 200
    config = created.json()

    listed = await client.get("/v1/email/", headers=auth_headers(lawyer_a))
    assert [c["id"] for c in listed.json()] == [config["id"]]

    # Another firm can neither see nor modify it.
    assert (await client.get("/v1/email/", headers=auth_headers(lawyer_b))).json() == []
    assert (await client.patch(f"/v1/email/{config['id']}/toggle", headers=auth_headers(lawyer_b))).status_code == 404
    assert (await client.delete(f"/v1/email/{config['id']}", headers=auth_headers(lawyer_b))).status_code == 404

    toggled = await client.patch(f"/v1/email/{config['id']}/toggle", headers=auth_headers(lawyer_a))
    assert toggled.status_code == 200 and toggled.json()["ingestion_enabled"] is False


async def test_viewer_cannot_create_email_config(client: AsyncClient, make_org, make_user):
    firm = await make_org()
    viewer = await make_user(firm, UserRole.VIEWER)
    resp = await client.post("/v1/email/", json={"email_address": "x@firm.co.il"}, headers=auth_headers(viewer))
    assert resp.status_code == 403


async def test_webhook_requires_valid_signature(client: AsyncClient, db_session, make_org, make_user):
    from app.db.models.email_config import EmailConfig

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    secret = "s" * 64
    db_session.add(
        EmailConfig(
            user_id=lawyer.id,
            organization_id=firm.id,
            email_address="intake@firm.co.il",
            provider="inbound",
            inbound_slug="intake-test-slug",
            webhook_secret=secret,
            is_active=True,
            ingestion_enabled=True,
        )
    )
    await db_session.flush()

    body = b"plain body without attachments"
    headers = {"content-type": "text/plain"}
    missing = await client.post("/v1/email/inbound/intake-test-slug", content=body, headers=headers)
    assert missing.status_code == 403

    bad = await client.post(
        "/v1/email/inbound/intake-test-slug", content=body, headers={**headers, "X-Webhook-Signature": "00" * 32}
    )
    assert bad.status_code == 403

    good_sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    good = await client.post(
        "/v1/email/inbound/intake-test-slug", content=body, headers={**headers, "X-Webhook-Signature": good_sig}
    )
    assert good.status_code == 200


async def test_raw_email_decodes_sender_and_skips_signature_logo(
    client: AsyncClient, db_session, make_org, make_user, monkeypatch
):
    """A forwarded email (raw RFC-822) with a Hebrew sender name, an inline logo and a PDF:
    the sender is stored readable and only the PDF becomes a document."""
    from email.message import EmailMessage

    from app.api.v1.endpoints import email as email_endpoint
    from app.db.models.email_config import EmailConfig

    firm = await make_org()
    lawyer = await make_user(firm, UserRole.LAWYER)
    secret = "k" * 64
    db_session.add(EmailConfig(
        user_id=lawyer.id, organization_id=firm.id, email_address="intake@firm.co.il", provider="inbound",
        inbound_slug="raw-mail-slug", webhook_secret=secret, is_active=True, ingestion_enabled=True,
    ))
    await db_session.flush()

    ingested = []

    class _Doc:
        id = 1

    async def _fake_process(db, **kwargs):
        ingested.append(kwargs)
        return _Doc()

    monkeypatch.setattr(email_endpoint.email_ingestion_service, "process_attachment", _fake_process)

    msg = EmailMessage()
    msg["From"] = '"יוסי מזרחי" <yossi@example.com>'
    msg["To"] = "raw-mail-slug@inbound.lexflow.app"
    msg["Subject"] = 'Fwd: החלטה בתיק ת"א 34567-08-26'
    msg.set_content("מצורפת ההחלטה.")
    msg.add_alternative("<p>מצורפת ההחלטה.<img src='cid:logo1'></p>", subtype="html")
    msg.get_payload()[1].add_related(b"\x89PNG\r\n\x1a\n" + b"0" * 2000, maintype="image", subtype="png",
                                     cid="<logo1>", filename="image001.png", disposition="inline")
    msg.add_attachment(b"%PDF-1.4\n" + b"1" * 5000, maintype="application", subtype="pdf", filename="decision.pdf")

    boundary = "----lexflowtestboundary"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"message\"; filename=\"m.eml\"\r\n"
        f"Content-Type: message/rfc822\r\n\r\n"
    ).encode() + msg.as_bytes() + f"\r\n--{boundary}--\r\n".encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    resp = await client.post(
        "/v1/email/inbound/raw-mail-slug",
        content=body,
        headers={"content-type": f"multipart/form-data; boundary={boundary}", "X-Webhook-Signature": signature},
    )
    assert resp.status_code == 200, resp.text
    assert [item["filename"] for item in ingested] == ["decision.pdf"]
    assert ingested[0]["email_from"] == "יוסי מזרחי <yossi@example.com>"
    assert ingested[0]["email_subject"] == 'Fwd: החלטה בתיק ת"א 34567-08-26'
