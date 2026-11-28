"""
Email Inbound Ingestion Service
================================
Processes a single email attachment through the full pipeline:
  FILE BYTES → storage → Document.create → background AI processing
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models.email_config import EmailConfig
from app.db.models.document import Document
from app.crud.document import document_crud
from app.schemas.document import DocumentCreate
from app.services.storage import storage_service
from app.services.audit import log_audit
from app.services import document_queue
from app.services.storage import ALLOWED_EXTENSIONS as STORAGE_EXTENSIONS, sniff_matches_extension

logger = logging.getLogger(__name__)

# ── Allowed MIME types ────────────────────────────────────────────────────────
# Attachments are accepted by extension AND verified by content sniffing (MIME headers
# from email senders are unreliable). Signature images in .txt etc. are skipped.
ALLOWED_EXTENSIONS = STORAGE_EXTENSIONS - {".txt"}

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # 20 MB


def _is_allowed(content_type: str, filename: str = "", file_bytes: bytes = b"", allow_text: bool = False) -> bool:
    ext = os.path.splitext(filename or "")[-1].lower()
    if ext == ".txt" and allow_text:
        return True  # an email body we chose to keep (court notifications)
    if ext not in ALLOWED_EXTENSIONS:
        return False
    return sniff_matches_extension(file_bytes[:8192], ext)


_COURT_SENDER = re.compile(r"court\.gov\.il|judiciary|נט[\s-]?המשפט", re.IGNORECASE)
_COURT_WORDS = re.compile(r"בית\s+(?:ה)?משפט|בית\s+הדין|נט[\s-]?המשפט|הרשות\s+השופטת")


def is_court_notification(sender: str, subject: str, body: str) -> bool:
    """A נט המשפט / court notification email: from the court system, or naming a court and
    carrying a court case number. These often have no attachment — the notice itself is
    the news (new decision, hearing set, document filed)."""
    from app.services.israeli_entities import extract_case_numbers

    if _COURT_SENDER.search(sender or ""):
        return True
    text = f"{subject or ''}\n{(body or '')[:6000]}"
    return bool(_COURT_WORDS.search(text) and extract_case_numbers(text))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class EmailIngestionService:

    async def process_attachment(
        self,
        db: AsyncSession,
        *,
        config: EmailConfig,
        filename: str,
        content_type: str,
        file_bytes: bytes,
        email_from: str,
        email_subject: str,
        email_received_at: datetime,
        allow_text: bool = False,
    ) -> Optional[Document]:
        """
        Run one attachment through the ingestion pipeline.
        Returns the created Document, or None if skipped.
        """
        logger.info("email_ingestion: received attachment size=%d bytes", len(file_bytes))

        # 1. MIME / extension guard
        if not _is_allowed(content_type, filename, file_bytes, allow_text=allow_text):
            logger.warning(
                "email_ingestion: SKIP — unsupported mime='%s' ext='%s' file='%s'",
                content_type, os.path.splitext(filename)[-1], filename,
            )
            return None

        # 2. Size guard
        if len(file_bytes) > MAX_ATTACHMENT_BYTES:
            logger.warning(
                "email_ingestion: SKIP — file too large (%d bytes) '%s'",
                len(file_bytes), filename,
            )
            return None

        # 3. Duplicate check
        file_hash = _sha256(file_bytes)
        if await _is_duplicate(db, file_hash, config.organization_id):
            logger.info("email_ingestion: SKIP — duplicate file '%s' (hash=%s)", filename, file_hash[:12])
            return None

        logger.info("email_ingestion: all checks passed — starting ingestion for '%s'", filename)

        stored = None
        try:
            # 4. Malware scan + tenant-prefixed storage
            import io

            from app.services.malware_scan import scan_fileobj

            await scan_fileobj(io.BytesIO(file_bytes))
            stored = await storage_service.store_bytes(
                file_bytes, organization_id=config.organization_id, filename=filename, category="email"
            )
            logger.info("email_ingestion: stored attachment (%d bytes)", stored.size)

            # 5. Create Document placeholder in DB
            owner_id = config.user_id
            doc_in = DocumentCreate(
                filename=filename[:255],
                s3_url=storage_service.reference_for(stored.key),
                case_id=None,
                content=None,
                classification="Pending Analysis",
                language=None,
                page_count=0,
            )
            document = await document_crud.create(
                db,
                doc_in,
                uploaded_by_user_id=owner_id,
                organization_id=config.organization_id,
                storage_key=stored.key,
                content_sha256=file_hash,
                file_size_bytes=stored.size,
                commit=False,
            )

            # 6. Stamp email provenance fields
            document.ingestion_method  = "email_inbound"
            document.email_from        = email_from
            document.email_subject     = email_subject
            document.email_received_at = email_received_at
            document.organization_id   = config.organization_id
            run_id = document_queue.prepare_run(document)
            db.add(document)
            await db.commit()
            logger.info("email_ingestion: document created doc_id=%d", document.id)

            # 7. Queue processing (the reaper requeues if the broker is briefly down)
            document_queue.dispatch(
                document.id,
                file_ref=stored.key,
                user_id=owner_id,
                organization_id=config.organization_id,
                run_id=run_id,
            )

            # 8. Update config stats
            config.total_ingested  = (config.total_ingested or 0) + 1
            config.last_received_at = datetime.utcnow()
            db.add(config)
            await db.commit()

            # 9. Audit log (non-fatal)
            try:
                await log_audit(
                    db,
                    event_type="email_document_auto_ingested",
                    organization_id=config.organization_id,
                    user_id=owner_id,
                    resource_type="document",
                    resource_id=str(document.id),
                    metadata_json={"file_hash": file_hash[:16]},
                )
            except Exception as audit_err:
                logger.warning("email_ingestion: audit log failed (non-fatal): %s", audit_err)

            logger.info("email_ingestion: ✅ SUCCESS  doc_id=%d  file='%s'", document.id, filename)
            return document

        except Exception as exc:
            logger.error("email_ingestion: failed to ingest attachment: %s", type(exc).__name__, exc_info=True)
            try:
                await db.rollback()
            except Exception:
                pass
            if stored is not None:
                await storage_service.delete(stored.key)
            return None


# Singleton
email_ingestion_service = EmailIngestionService()


async def _is_duplicate(db: AsyncSession, file_hash: str, org_id: Optional[int]) -> bool:
    """Return True if this exact file was already ingested for this org."""
    stmt = select(Document.id).where(
        Document.ingestion_method == "email_inbound",
        Document.content_sha256 == file_hash,
        Document.organization_id == org_id,
    ).limit(1)
    result = await db.execute(stmt)
    return result.first() is not None
