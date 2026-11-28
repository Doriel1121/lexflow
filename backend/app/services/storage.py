"""Unified object storage.

One implementation for every S3-compatible provider (AWS S3, Backblaze B2,
Cloudflare R2, MinIO) plus a local-disk backend for development.

Rules:
  * Object keys are generated server-side and always tenant-prefixed:
    ``org/{org_id}/{category}/{uuid}/{safe_filename}``. Keys are never derived
    from user input alone and never accepted from clients.
  * The database stores the key (``documents.storage_key``). URLs are minted on
    demand: short-lived presigned URLs for cloud backends, signed API URLs for
    local storage. Nothing is publicly readable.
  * Uploads are streamed to a spooled temp file (bounded memory), size-limited
    while streaming, content-sniffed against the extension, SHA-256 hashed and
    optionally malware-scanned before they reach the bucket.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import tempfile
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

from fastapi import HTTPException, UploadFile

from app.core.config import settings

logger = logging.getLogger(__name__)

# .doc (legacy binary Word) is rejected: it cannot be parsed reliably — users save as DOCX/PDF.
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}
MAX_FILE_SIZE = settings.max_upload_bytes  # kept for backwards-compatible imports

CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".txt": "text/plain; charset=utf-8",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

_MAGIC = {
    ".pdf": (b"%PDF-",),
    ".docx": (b"PK\x03\x04",),
    ".doc": (b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xFF\xD8\xFF",),
    ".jpeg": (b"\xFF\xD8\xFF",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
}

_CHUNK = 1024 * 1024


@dataclass
class StoredObject:
    key: str
    size: int
    sha256: str
    content_type: str


# ── Key helpers ───────────────────────────────────────────────────────────
def safe_filename(filename: Optional[str], default: str = "file") -> str:
    """Basename only, no control/path characters, bounded length. Hebrew is preserved."""
    name = unicodedata.normalize("NFC", (filename or "").replace("\\", "/").split("/")[-1]).strip()
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "_", name)
    name = name.lstrip(".") or default
    stem, ext = os.path.splitext(name)
    ext = ext[:10].lower()
    return (stem[:150] or default) + ext


def display_filename(filename: Optional[str], default: str = "document") -> str:
    """The name people see. Browsers percent-encode '"', CR and LF in multipart filenames
    (HTML spec), and Hebrew names carry '"' all the time (ת"א, בע"מ), so decode those three;
    drop paths and control characters. Storage keys still go through safe_filename."""
    name = (filename or "").replace("%22", '"').replace("%0D", "").replace("%0A", "")
    name = unicodedata.normalize("NFC", name.replace("\\", "/").split("/")[-1])
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:255] or default


def build_object_key(organization_id: Optional[int], category: str, filename: Optional[str]) -> str:
    org_part = str(int(organization_id)) if organization_id else "unassigned"
    category = re.sub(r"[^a-z0-9_-]", "", (category or "docs").lower()) or "docs"
    return f"org/{org_part}/{category}/{uuid.uuid4().hex}/{safe_filename(filename)}"


def validate_extension(filename: Optional[str]) -> str:
    if not filename:
        raise HTTPException(status_code=400, detail="No filename provided")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"File type '{ext or '?'}' not allowed. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )
    return ext


def sniff_matches_extension(head: bytes, ext: str) -> bool:
    """True when the first bytes are consistent with the claimed extension."""
    if ext in _MAGIC:
        return any(head.startswith(sig) for sig in _MAGIC[ext])
    if ext == ".txt":
        if b"\x00" in head[:8192]:
            return False
        try:
            head[:8192].decode("utf-8")
            return True
        except UnicodeDecodeError:
            # Tolerate a truncated multi-byte char at the boundary, and legacy Hebrew encodings.
            try:
                head[:8190].decode("utf-8")
                return True
            except UnicodeDecodeError:
                try:
                    head[:8192].decode("cp1255")
                    return True
                except UnicodeDecodeError:
                    return False
    return False


def content_disposition(filename: str, disposition: str = "attachment") -> str:
    disposition = "inline" if disposition == "inline" else "attachment"
    ascii_fallback = (
        unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode("ascii") or "document"
    ).replace('"', "")
    return f"{disposition}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"


async def spool_upload(file: UploadFile, *, max_bytes: int, ext: str) -> Tuple[BinaryIO, int, str]:
    """Stream an UploadFile into a spooled temp file; enforce size and content type."""
    spooled = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    digest = hashlib.sha256()
    total = 0
    head = b""
    try:
        while True:
            chunk = await file.read(_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail=f"File too large (max {max_bytes // (1024 * 1024)} MB)")
            if len(head) < 8192:
                head += chunk[: 8192 - len(head)]
            digest.update(chunk)
            spooled.write(chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="The file is empty.")
        if not sniff_matches_extension(head, ext):
            raise HTTPException(status_code=400, detail="File content does not match its extension.")
        spooled.seek(0)
        return spooled, total, digest.hexdigest()
    except Exception:
        spooled.close()
        raise


# ── Backends ──────────────────────────────────────────────────────────────
class BaseStorage:
    backend_name = "base"
    is_local = False

    async def put_fileobj(self, fileobj: BinaryIO, key: str, content_type: str) -> None:
        raise NotImplementedError

    async def delete(self, key: str) -> bool:
        raise NotImplementedError

    async def download_to_temp(self, key: str) -> str:
        raise NotImplementedError

    async def presigned_url(self, key: str, *, filename: str, disposition: str, ttl: int) -> Optional[str]:
        return None

    def local_path(self, key: str) -> Optional[Path]:
        return None

    async def exists(self, key: str) -> bool:
        raise NotImplementedError

    # ── High-level helpers ────────────────────────────────────────────
    async def store_upload(
        self,
        file: UploadFile,
        *,
        organization_id: Optional[int],
        category: str = "docs",
        max_bytes: Optional[int] = None,
    ) -> StoredObject:
        ext = validate_extension(file.filename)
        spooled, size, sha = await spool_upload(file, max_bytes=max_bytes or settings.max_upload_bytes, ext=ext)
        try:
            from app.services.malware_scan import scan_fileobj

            await scan_fileobj(spooled)
            spooled.seek(0)
            key = build_object_key(organization_id, category, file.filename)
            content_type = CONTENT_TYPES.get(ext, "application/octet-stream")
            await self.put_fileobj(spooled, key, content_type)
            return StoredObject(key=key, size=size, sha256=sha, content_type=content_type)
        finally:
            spooled.close()

    async def store_bytes(
        self,
        content: bytes,
        *,
        organization_id: Optional[int],
        filename: str,
        category: str = "docs",
        content_type: Optional[str] = None,
    ) -> StoredObject:
        import io

        key = build_object_key(organization_id, category, filename)
        ext = Path(filename).suffix.lower()
        ctype = content_type or CONTENT_TYPES.get(ext, "application/octet-stream")
        await self.put_fileobj(io.BytesIO(content), key, ctype)
        return StoredObject(key=key, size=len(content), sha256=hashlib.sha256(content).hexdigest(), content_type=ctype)

    def reference_for(self, key: str) -> str:
        """Non-public internal reference persisted in the legacy ``s3_url`` column."""
        return f"storage://{self.backend_name}/{key}"

    def key_from_reference(self, value: Optional[str]) -> Optional[str]:
        """Resolve a storage key from ``storage://`` refs and legacy URL formats."""
        if not value:
            return None
        if value.startswith("storage://"):
            return value.split("/", 3)[3] if value.count("/") >= 3 else None
        return self._legacy_key_from_url(value)

    def _legacy_key_from_url(self, url: str) -> Optional[str]:
        return None

    # ── Backwards-compatible API (older call sites) ───────────────────
    async def save_file_bytes(self, content: bytes, destination: str, filename: str) -> Tuple[str, str]:
        stored = await self.store_bytes(content, organization_id=None, filename=filename, category=destination.split("/")[0])
        return self.reference_for(stored.key), stored.key

    async def delete_file_by_url(self, url: str) -> bool:
        key = self.key_from_reference(url)
        return await self.delete(key) if key else False

    async def get_file_for_processing(self, key: str) -> str:
        return await self.download_to_temp(key)


class LocalStorage(BaseStorage):
    backend_name = "local"
    is_local = True

    def __init__(self) -> None:
        base_dir = Path(__file__).resolve().parent.parent.parent
        self.upload_dir = (base_dir / "uploads").resolve()
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        path = (self.upload_dir / key).resolve()
        if path != self.upload_dir and self.upload_dir not in path.parents:
            raise ValueError("Storage key escapes the upload directory")
        return path

    async def put_fileobj(self, fileobj: BinaryIO, key: str, content_type: str) -> None:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)

        def _write():
            with open(path, "wb") as out:
                shutil.copyfileobj(fileobj, out, _CHUNK)

        await asyncio.to_thread(_write)

    async def delete(self, key: str) -> bool:
        try:
            path = self._resolve(key)
        except ValueError:
            return False
        if path.is_file():
            path.unlink()
            return True
        return False

    async def exists(self, key: str) -> bool:
        try:
            return self._resolve(key).is_file()
        except ValueError:
            return False

    async def download_to_temp(self, key: str) -> str:
        path = self._resolve(key)
        if not path.is_file():
            raise FileNotFoundError(f"Stored object not found: {key}")
        return str(path)  # already local; callers must not delete paths inside upload_dir

    def local_path(self, key: str) -> Optional[Path]:
        try:
            path = self._resolve(key)
        except ValueError:
            return None
        return path if path.is_file() else None

    def _legacy_key_from_url(self, url: str) -> Optional[str]:
        marker = "/uploads/"
        idx = url.find(marker)
        if idx != -1:
            return unquote(url[idx + len(marker):].split("?", 1)[0])
        # Absolute filesystem paths stored by very old rows.
        try:
            path = Path(url).resolve()
            if self.upload_dir in path.parents:
                return str(path.relative_to(self.upload_dir)).replace("\\", "/")
        except (OSError, ValueError):
            pass
        return None


class S3CompatibleStorage(BaseStorage):
    def __init__(
        self,
        *,
        backend_name: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        endpoint_url: Optional[str] = None,
        region: Optional[str] = None,
        server_side_encryption: Optional[str] = None,
    ) -> None:
        import boto3
        from botocore.config import Config

        if not bucket:
            raise ValueError(f"{backend_name}: bucket name is not configured")
        self.backend_name = backend_name
        self.bucket = bucket
        self.endpoint_url = endpoint_url or None
        self.sse = server_side_encryption or None
        self.client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
            region_name=region or None,
            config=Config(signature_version="s3v4", retries={"max_attempts": 5, "mode": "standard"}),
        )
        logger.info("Object storage ready: backend=%s bucket=%s", backend_name, bucket)

    async def put_fileobj(self, fileobj: BinaryIO, key: str, content_type: str) -> None:
        extra = {"ContentType": content_type}
        if self.sse:
            extra["ServerSideEncryption"] = self.sse
        try:
            await asyncio.to_thread(self.client.upload_fileobj, fileobj, self.bucket, key, ExtraArgs=extra)
        except Exception as exc:
            logger.error("storage_put_failed backend=%s error=%s", self.backend_name, type(exc).__name__)
            raise HTTPException(status_code=502, detail="File storage is temporarily unavailable.") from exc

    async def delete(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:
            logger.error("storage_delete_failed backend=%s error=%s", self.backend_name, type(exc).__name__)
            return False

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self.client.head_object, Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    async def download_to_temp(self, key: str) -> str:
        suffix = Path(key).suffix or ""
        fd, temp_path = tempfile.mkstemp(prefix="lexflow_", suffix=suffix)
        os.close(fd)
        try:
            await asyncio.to_thread(self.client.download_file, self.bucket, key, temp_path)
            return temp_path
        except Exception as exc:
            Path(temp_path).unlink(missing_ok=True)
            raise FileNotFoundError(f"Could not download stored object ({type(exc).__name__})") from exc

    async def presigned_url(self, key: str, *, filename: str, disposition: str, ttl: int) -> Optional[str]:
        ext = Path(filename).suffix.lower()
        params = {
            "Bucket": self.bucket,
            "Key": key,
            "ResponseContentDisposition": content_disposition(filename, disposition),
            "ResponseContentType": CONTENT_TYPES.get(ext, "application/octet-stream"),
        }
        return await asyncio.to_thread(
            self.client.generate_presigned_url, "get_object", Params=params, ExpiresIn=int(ttl)
        )

    def _legacy_key_from_url(self, url: str) -> Optional[str]:
        parsed = urlparse(url)
        path = unquote(parsed.path.lstrip("/"))
        for prefix in (f"file/{self.bucket}/", f"{self.bucket}/"):
            if path.startswith(prefix):
                return path[len(prefix):]
        # Virtual-hosted style: https://bucket.s3.region.amazonaws.com/key
        if parsed.netloc.startswith(f"{self.bucket}."):
            return path or None
        return path or None


def _build_storage() -> BaseStorage:
    backend = (settings.STORAGE_BACKEND or "").strip().lower()
    if not backend:
        backend = "b2" if settings.B2_ENABLED else "r2" if settings.R2_ENABLED else "local"
    sse_default = (os.getenv("STORAGE_SSE") if os.getenv("STORAGE_SSE") is not None else None)

    if backend == "s3":
        return S3CompatibleStorage(
            backend_name="s3",
            bucket=settings.S3_BUCKET_NAME,
            access_key=settings.S3_ACCESS_KEY_ID,
            secret_key=settings.S3_SECRET_ACCESS_KEY,
            endpoint_url=os.getenv("S3_ENDPOINT_URL") or None,
            region=settings.S3_REGION,
            server_side_encryption=sse_default if sse_default is not None else "AES256",
        )
    if backend == "b2":
        return S3CompatibleStorage(
            backend_name="b2",
            bucket=settings.B2_BUCKET_NAME,
            access_key=settings.B2_APPLICATION_KEY_ID,
            secret_key=settings.B2_APPLICATION_KEY,
            endpoint_url=settings.B2_ENDPOINT_URL,
            region=None,
            server_side_encryption=sse_default if sse_default is not None else "AES256",
        )
    if backend == "r2":
        return S3CompatibleStorage(
            backend_name="r2",
            bucket=settings.R2_BUCKET_NAME,
            access_key=settings.R2_ACCESS_KEY_ID,
            secret_key=settings.R2_SECRET_ACCESS_KEY,
            endpoint_url=settings.R2_ENDPOINT_URL,
            region="auto",
            # R2 always encrypts at rest and rejects SSE headers.
            server_side_encryption=sse_default or None,
        )
    return LocalStorage()


def get_storage_service() -> BaseStorage:
    return storage_service


storage_service: BaseStorage = _build_storage()


def resolve_document_key(document) -> Optional[str]:
    """Storage key for a Document row (new ``storage_key`` column or legacy ``s3_url``)."""
    key = getattr(document, "storage_key", None)
    if key:
        return key
    return storage_service.key_from_reference(getattr(document, "s3_url", None))


@contextmanager
def temporary_local_copy(path: str):
    """Yield ``path`` and delete it afterwards if it is a temp download (never upload_dir files)."""
    try:
        yield path
    finally:
        cleanup_temp_path(path)


def cleanup_temp_path(path: Optional[str]) -> None:
    if not path:
        return
    try:
        candidate = Path(path).resolve()
        tmp_root = Path(tempfile.gettempdir()).resolve()
        if tmp_root in candidate.parents and candidate.name.startswith("lexflow_"):
            candidate.unlink(missing_ok=True)
    except OSError:
        pass
