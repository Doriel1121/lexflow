"""Unit tests for upload streaming and validation in the unified storage service.

Uploads are spooled in chunks (bounded memory), rejected as soon as they exceed the
size limit, content-sniffed against the claimed extension, hashed, and stored under a
tenant-prefixed, server-generated key. No database required.
"""
import hashlib
import io

import pytest
from fastapi import HTTPException, UploadFile

from app.services.storage import LocalStorage, spool_upload, validate_extension


class CountingFile(io.BytesIO):
    """BytesIO that records how many bytes were actually read (early-abort check)."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.bytes_read = 0

    def read(self, size=-1):
        chunk = super().read(size)
        self.bytes_read += len(chunk)
        return chunk


PDF = b"%PDF-1.7\n" + b"0" * 5000


@pytest.fixture
def storage(tmp_path):
    s = LocalStorage()
    s.upload_dir = tmp_path
    return s


async def test_upload_small_file_succeeds(storage, tmp_path):
    stored = await storage.store_upload(UploadFile(filename="contract.pdf", file=io.BytesIO(PDF)), organization_id=7)
    assert stored.key.startswith("org/7/docs/") and stored.key.endswith("/contract.pdf")
    assert stored.size == len(PDF)
    assert stored.sha256 == hashlib.sha256(PDF).hexdigest()
    assert (tmp_path / stored.key).read_bytes() == PDF


async def test_upload_rejects_oversized_file_early():
    big = CountingFile(b"%PDF-" + b"x" * (5 * 1024 * 1024))
    with pytest.raises(HTTPException) as exc:
        await spool_upload(UploadFile(filename="big.pdf", file=big), max_bytes=1024 * 1024, ext=".pdf")
    assert exc.value.status_code == 413
    # Stopped reading shortly after crossing the limit instead of consuming everything.
    assert big.bytes_read <= 2 * 1024 * 1024 + 1


async def test_upload_accepts_exactly_at_limit():
    data = b"%PDF-" + b"x" * (1024 - 5)
    spooled, size, _ = await spool_upload(UploadFile(filename="edge.pdf", file=io.BytesIO(data)), max_bytes=1024, ext=".pdf")
    spooled.close()
    assert size == 1024


async def test_upload_rejects_invalid_extension():
    with pytest.raises(HTTPException) as exc:
        validate_extension("malware.exe")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException):
        validate_extension("legacy.doc")  # binary .doc is not supported


async def test_upload_rejects_empty_filename():
    with pytest.raises(HTTPException) as exc:
        validate_extension("")
    assert exc.value.status_code == 400


async def test_upload_rejects_empty_and_mismatched_content():
    with pytest.raises(HTTPException) as exc:
        await spool_upload(UploadFile(filename="empty.pdf", file=io.BytesIO(b"")), max_bytes=1024, ext=".pdf")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        await spool_upload(UploadFile(filename="x.png", file=io.BytesIO(b"%PDF-1.4")), max_bytes=1024, ext=".png")
    assert exc.value.status_code == 400


async def test_hebrew_text_files_are_accepted():
    hebrew = "הסכם שכירות בין הצדדים".encode("utf-8")
    spooled, size, _ = await spool_upload(UploadFile(filename="הסכם.txt", file=io.BytesIO(hebrew)), max_bytes=1024, ext=".txt")
    spooled.close()
    assert size == len(hebrew)


async def test_same_filename_never_collides(storage):
    a = await storage.store_upload(UploadFile(filename="contract.pdf", file=io.BytesIO(PDF)), organization_id=1)
    b = await storage.store_upload(UploadFile(filename="contract.pdf", file=io.BytesIO(PDF)), organization_id=2)
    c = await storage.store_upload(UploadFile(filename="contract.pdf", file=io.BytesIO(PDF)), organization_id=1)
    assert len({a.key, b.key, c.key}) == 3
    assert await storage.delete(a.key) and await storage.exists(b.key) and await storage.exists(c.key)


async def test_path_traversal_filenames_stay_inside_upload_dir(storage, tmp_path):
    stored = await storage.store_upload(
        UploadFile(filename="../../../etc/passwd.txt", file=io.BytesIO(b"hello")), organization_id=1
    )
    path = (tmp_path / stored.key).resolve()
    assert tmp_path.resolve() in path.parents
    assert stored.key.endswith("/passwd.txt")


def test_display_filename_restores_quotes_browsers_percent_encode():
    from app.services.storage import display_filename

    # Browsers send '"' in a multipart filename as %22 — Hebrew names carry it all the time.
    assert display_filename('החלטה ת%22א 45678-09-26.pdf') == 'החלטה ת"א 45678-09-26.pdf'
    assert display_filename('C:\fakepath\יזמות הצפון בע%22מ.docx') == 'יזמות הצפון בע"מ.docx'
    assert display_filename("bad\x00name%0A.pdf") == "badname.pdf"
    assert display_filename("", default="document") == "document"
