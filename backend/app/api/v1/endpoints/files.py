"""Signed file streaming for the local storage backend (development / single-node).

Cloud backends never use this: they return presigned object-storage URLs directly.
The token is short-lived, bound to one document and one user, and re-validated
against the user's current organization and status on every request.
"""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_db
from app.core.security import TokenError, decode_token
from app.db.models.document import Document
from app.db.models.user import User
from app.services.storage import CONTENT_TYPES, content_disposition, resolve_document_key, safe_filename, storage_service

router = APIRouter()


@router.get("/{token}", include_in_schema=False)
async def stream_file(token: str, db: AsyncSession = Depends(get_db)):
    not_found = HTTPException(status_code=404, detail="Not found")
    try:
        payload = decode_token(token, "download")
    except TokenError:
        raise not_found
    document = await db.get(Document, int(payload.get("doc", 0)))
    user = await db.get(User, int(payload.get("uid", 0)))
    if not document or not user or not user.is_active or document.organization_id != user.organization_id:
        raise not_found

    key = resolve_document_key(document)
    local = storage_service.local_path(key) if key else None
    if local is None:
        raise not_found
    filename = safe_filename(document.filename, default=f"document-{document.id}")
    ext = local.suffix.lower()
    return FileResponse(
        path=str(local),
        media_type=CONTENT_TYPES.get(ext, "application/octet-stream"),
        headers={
            "Content-Disposition": content_disposition(filename, payload.get("disp", "attachment")),
            "Cache-Control": "private, no-store",
        },
    )
