"""
Email Endpoints
================
– Inbound webhook: POST /v1/email/inbound/{slug}   (public, HMAC-protected)
– Email config management: CRUD for user email accounts
– Legacy message listing (kept for UI compatibility)
"""
import email as email_lib
import hashlib
import hmac
import logging
import os
import re
from datetime import datetime
from email.header import decode_header, make_header
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import require_tenant_context, TENANT_WRITE_ROLES, get_db, RoleChecker
from app.db.models.email_config import EmailConfig, _generate_slug, _generate_secret
from app.db.models.email_message import EmailMessage
from app.db.models.user import User, UserRole
from app.schemas.email import EmailConfigCreate, EmailConfigResponse
from app.services.email_ingestion import email_ingestion_service

logger = logging.getLogger(__name__)
router = APIRouter()

WEBHOOK_MAX_BYTES = 40 * 1024 * 1024  # whole email incl. attachments

INBOUND_DOMAIN = "inbound.lexflow.app"


def _decode_header_value(raw: str) -> str:
    """Decode RFC 2047 headers ("=?utf-8?b?...?= <a@b>" → "יוסי מזרחי <a@b>")."""
    try:
        return str(make_header(decode_header(raw or ""))).strip()
    except Exception:
        parts = decode_header(raw or "")
        return "".join(
            chunk.decode(enc or "utf-8", errors="replace") if isinstance(chunk, bytes) else chunk
            for chunk, enc in parts
        ).strip()


def _html_to_text(html: str) -> str:
    """Plain text from an HTML email body (court notices are often HTML-only)."""
    import html as _html

    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t]+", " ", _html.unescape(text)).strip()


# Logos, social icons and signature images embedded in the body are not documents.
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff"}
TINY_IMAGE_BYTES = 20 * 1024
INLINE_IMAGE_MAX_BYTES = 200 * 1024


def _is_signature_image(content_type: str, filename: str, data: bytes, *, inline: bool) -> bool:
    is_image = (content_type or "").lower().startswith("image/") or (
        os.path.splitext(filename or "")[1].lower() in _IMAGE_EXTENSIONS
    )
    if not is_image:
        return False
    return len(data) < TINY_IMAGE_BYTES or (inline and len(data) < INLINE_IMAGE_MAX_BYTES)


# ---------------------------------------------------------------------------
# INBOUND WEBHOOK  — POST /v1/email/inbound/{slug}
# ---------------------------------------------------------------------------

@router.post("/inbound/{slug}", include_in_schema=True)
async def email_inbound_webhook(
    slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Inbound email webhook.
    In development (APP_ENV=development) the HMAC signature check is skipped
    so you can test directly from Postman / curl without a signature header.
    """
    logger.info("webhook: received POST for slug='%s'", slug)

    # 1. Look up config
    result = await db.execute(
        select(EmailConfig).where(
            EmailConfig.inbound_slug == slug,
            EmailConfig.is_active == True,
        )
    )
    config = result.scalar_one_or_none()

    if not config:
        logger.warning("webhook: slug='%s' not found in DB", slug)
        raise HTTPException(status_code=404, detail="Inbound address not found")

    if not config.ingestion_enabled:
        logger.info("webhook: ingestion disabled for slug='%s'", slug)
        return {"status": "ingestion_disabled"}

    logger.info("webhook: config found  id=%d  org_id=%s", config.id, config.organization_id)

    # 2. HMAC signature check — skipped entirely in development
    declared = int(request.headers.get("content-length") or 0)
    if declared > WEBHOOK_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    raw_body   = await request.body()
    if len(raw_body) > WEBHOOK_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    sig_header = request.headers.get("X-Webhook-Signature", "")
    is_dev     = settings.is_development

    if sig_header:
        expected = hmac.new(
            config.webhook_secret.encode(),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, sig_header.lower()):
            logger.warning("webhook: invalid HMAC signature for slug='%s'", slug)
            raise HTTPException(status_code=403, detail="Invalid webhook signature")
        logger.info("webhook: HMAC signature valid")
    elif not is_dev:
        logger.warning("webhook: missing signature and not in dev mode — rejecting")
        raise HTTPException(status_code=403, detail="Missing webhook signature")
    else:
        logger.info("webhook: development mode — skipping HMAC check")

    # 3. Parse multipart form-data
    content_type = request.headers.get("content-type", "")
    logger.info("webhook: content-type='%s'", content_type)

    attachments  = []
    email_from   = ""
    email_subject = ""
    email_received_at = datetime.utcnow()
    email_body = ""

    if "multipart/form-data" in content_type:
        form = await request.form()
        logger.info("webhook: form keys = %s", list(form.keys()))

        # Mode A — raw RFC-822 message (Postal)
        if "message" in form:
            logger.info("webhook: parsing Mode A (raw RFC-822 message field)")
            raw_msg_field = form["message"]
            raw_bytes = (
                await raw_msg_field.read()
                if hasattr(raw_msg_field, "read")
                else str(raw_msg_field).encode()
            )
            msg = email_lib.message_from_bytes(raw_bytes)
            email_from    = _decode_header_value(msg.get("From", ""))
            email_subject = _decode_header_value(msg.get("Subject", ""))

            for part in msg.walk():
                if part.get_content_maintype() == "multipart":
                    continue
                fname = part.get_filename()
                if not fname and part.get_content_type() in ("text/plain", "text/html") and not email_body:
                    payload = part.get_payload(decode=True) or b""
                    charset = part.get_content_charset() or "utf-8"
                    text = payload.decode(charset, errors="replace")
                    email_body = _html_to_text(text) if part.get_content_type() == "text/html" else text
                if fname:
                    data = part.get_payload(decode=True) or b""
                    inline = part.get_content_disposition() == "inline" or bool(part.get("Content-ID"))
                    if _is_signature_image(part.get_content_type(), fname, data, inline=inline):
                        logger.info("webhook: skipping embedded image '%s' (%d bytes)", fname, len(data))
                        continue
                    attachments.append({
                        "filename":     _decode_header_value(fname),
                        "content_type": part.get_content_type(),
                        "bytes":        data,
                    })

        # Mode B — separate form fields (SendGrid / Mailgun / Postman)
        else:
            logger.info("webhook: parsing Mode B (separate form fields)")
            email_from    = _decode_header_value(str(form.get("from", form.get("sender", ""))))
            email_subject = _decode_header_value(str(form.get("subject", "")))
            email_body = str(form.get("text") or form.get("body-plain") or "") or _html_to_text(str(form.get("html") or ""))
            logger.info("webhook: from='%s'  subject='%s'", email_from, email_subject)

            idx = 1
            while f"attachment{idx}" in form:
                att = form[f"attachment{idx}"]
                logger.info(
                    "webhook: found attachment%d  filename='%s'  content_type='%s'  has_read=%s",
                    idx,
                    getattr(att, "filename", "?"),
                    getattr(att, "content_type", "?"),
                    hasattr(att, "read"),
                )
                if hasattr(att, "read"):
                    data = await att.read()
                    # If Postman sends application/octet-stream but filename ends in .pdf,
                    # force content_type to application/pdf
                    ct = att.content_type or "application/octet-stream"
                    fn = att.filename or f"attachment{idx}.pdf"
                    if ct == "application/octet-stream" and fn.lower().endswith(".pdf"):
                        ct = "application/pdf"
                        logger.info("webhook: overriding octet-stream → application/pdf for '%s'", fn)
                    if _is_signature_image(ct, fn, data, inline=False):
                        logger.info("webhook: skipping small image '%s' (%d bytes)", fn, len(data))
                        idx += 1
                        continue
                    attachments.append({
                        "filename":     fn,
                        "content_type": ct,
                        "bytes":        data,
                    })
                idx += 1

    elif "application/json" in content_type:
        import json, base64
        logger.info("webhook: parsing JSON payload")
        payload       = json.loads(raw_body)
        email_from    = payload.get("from", "")
        email_subject = payload.get("subject", "")
        email_body = payload.get("text") or _html_to_text(payload.get("html") or "")
        for att in payload.get("attachments", []):
            attachments.append({
                "filename":     att.get("filename", "attachment.pdf"),
                "content_type": att.get("content-type", "application/pdf"),
                "bytes":        base64.b64decode(att.get("content", "")),
            })

    logger.info("webhook: parsed %d attachment(s)", len(attachments))

    if not attachments:
        from app.services.email_ingestion import is_court_notification

        if email_body.strip() and is_court_notification(email_from, email_subject, email_body):
            # A נט המשפט notice with no attachment: the notice itself is the news (decision
            # given, hearing set). Keep it as a text document so the pipeline extracts the
            # case number and deadlines and routes it to the case.
            subject_part = re.sub(r'[\\/:*?"<>|]+', " ", email_subject or "")[:80].strip() or "הודעה"
            doc = await email_ingestion_service.process_attachment(
                db,
                config=config,
                filename=f"הודעת בית המשפט - {subject_part}.txt",
                content_type="text/plain",
                file_bytes=f"{email_subject}\n\n{email_body}".encode("utf-8"),
                email_from=email_from,
                email_subject=email_subject,
                email_received_at=email_received_at,
                allow_text=True,
            )
            logger.info("webhook: court notification without attachments ingested=%s", bool(doc))
            return {"status": "ok", "processed": 1 if doc else 0, "court_notification": True}
        logger.info("webhook: no attachments found — returning no_attachments")
        return {"status": "no_attachments", "processed": 0}

    # 4. Run ingestion pipeline for each attachment
    processed = 0
    skipped   = 0
    for att in attachments:
        logger.info(
            "webhook: ingesting '%s'  mime='%s'  size=%d",
            att["filename"], att["content_type"], len(att["bytes"]),
        )
        doc = await email_ingestion_service.process_attachment(
            db,
            config=config,
            filename=att["filename"],
            content_type=att["content_type"],
            file_bytes=att["bytes"],
            email_from=email_from,
            email_subject=email_subject,
            email_received_at=email_received_at,
        )
        if doc:
            processed += 1
            logger.info("webhook: ✅ processed → doc_id=%d", doc.id)
        else:
            skipped += 1
            logger.warning("webhook: ⚠️ skipped attachment '%s'", att["filename"])

    logger.info("webhook: done  processed=%d  skipped=%d", processed, skipped)
    return {"status": "ok", "processed": processed, "skipped": skipped}


# ---------------------------------------------------------------------------
# Email Config CRUD
# ---------------------------------------------------------------------------

@router.get("/", response_model=List[EmailConfigResponse])
async def get_email_configs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_tenant_context),
):
    result = await db.execute(
        select(EmailConfig).where(EmailConfig.user_id == current_user.id)
    )
    return result.scalars().all()


@router.post("/", response_model=EmailConfigResponse)
async def create_email_config(
    config_in: EmailConfigCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_tenant_context),
):
    if current_user.role not in TENANT_WRITE_ROLES:
        raise HTTPException(status_code=403, detail="Operation not permitted")
    for _ in range(5):
        slug = _generate_slug(config_in.email_address)
        existing = await db.execute(
            select(EmailConfig).where(EmailConfig.inbound_slug == slug)
        )
        if not existing.scalar_one_or_none():
            break

    config = EmailConfig(
        user_id=current_user.id,
        organization_id=getattr(current_user, "organization_id", None),
        email_address=config_in.email_address,
        provider="inbound",
        inbound_slug=slug,
        webhook_secret=_generate_secret(),
        is_active=True,
        ingestion_enabled=True,
    )
    db.add(config)
    await db.commit()
    await db.refresh(config)
    return config


@router.delete("/{config_id}")
async def delete_email_config(
    config_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_tenant_context),
):
    config = await db.get(EmailConfig, config_id)
    if not config or config.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Email config not found")
    await db.delete(config)
    await db.commit()
    return {"status": "deleted"}


@router.patch("/{config_id}/toggle")
async def toggle_email_config(
    config_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_tenant_context),
):
    config = await db.get(EmailConfig, config_id)
    if not config or config.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Email config not found")
    config.ingestion_enabled = not config.ingestion_enabled
    db.add(config)
    await db.commit()
    return {"ingestion_enabled": config.ingestion_enabled}


# ---------------------------------------------------------------------------
# Legacy message listing
# ---------------------------------------------------------------------------

@router.get("/messages")
async def get_all_messages(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(RoleChecker(list(UserRole))),
    limit: int = 50,
):
    user_config_ids_result = await db.execute(
        select(EmailConfig.id).where(EmailConfig.user_id == current_user.id)
    )
    config_ids = [c[0] for c in user_config_ids_result.all()]
    if not config_ids:
        return []

    query = (
        select(EmailMessage)
        .where(EmailMessage.email_config_id.in_(config_ids))
        .order_by(desc(EmailMessage.received_date))
        .limit(limit)
    )
    result = await db.execute(query)
    messages = result.scalars().all()

    return [
        {
            "id": m.id,
            "from": m.from_address,
            "subject": m.subject,
            "text": m.body[:200] if m.body else "",
            "date": m.received_date.strftime("%Y-%m-%d %H:%M") if m.received_date else "Unknown",
            "unread": not m.is_read,
            "attachments": [f"attachment_{i}.pdf" for i in range(m.attachment_count)],
        }
        for m in messages
    ]
