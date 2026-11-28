"""PDF merge / stamp / split helpers built on permissively licensed libraries
(pypdf — BSD, reportlab — BSD). Replaces PyMuPDF, whose AGPL licence would require
publishing the service's source code or buying a commercial licence."""
from __future__ import annotations

from io import BytesIO
from typing import Iterable

from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"


def page_count(data: bytes) -> int:
    return len(PdfReader(BytesIO(data)).pages)


def _to_bytes(writer: PdfWriter) -> bytes:
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def merge(documents: Iterable[bytes]) -> bytes:
    writer = PdfWriter()
    for data in documents:
        for page in PdfReader(BytesIO(data)).pages:
            writer.add_page(page)
    return _to_bytes(writer)


def _number_overlay(width: float, height: float, label: str) -> PdfReader:
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=(width, height))
    c.setFont("Helvetica", 8.5)
    c.setFillColorRGB(0.3, 0.4, 0.5)
    c.drawRightString(width - 36, 24, label)
    c.save()
    buffer.seek(0)
    return PdfReader(buffer)


def stamp_page_numbers(data: bytes) -> bytes:
    """'Page N of M' in the bottom margin of every page."""
    reader = PdfReader(BytesIO(data))
    total = len(reader.pages)
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        width, height = float(page.mediabox.width), float(page.mediabox.height)
        page.merge_page(_number_overlay(width, height, f"Page {index + 1} of {total}").pages[0])
        writer.add_page(page)
    return _to_bytes(writer)


def slice_pages(data: bytes, start: int, end: int) -> bytes:
    reader = PdfReader(BytesIO(data))
    writer = PdfWriter()
    for i in range(start, end + 1):
        writer.add_page(reader.pages[i])
    return _to_bytes(writer)


def split_by_size(data: bytes, max_bytes: int) -> list[tuple[int, int, bytes]]:
    """Split into consecutive page ranges whose PDFs are each <= max_bytes (a single page
    larger than the limit becomes its own chunk). Returns [(start, end, chunk_bytes)]."""
    total = page_count(data)
    if total == 0:
        return []
    if len(data) <= max_bytes:
        return [(0, total - 1, data)]
    # Estimate per-page cost once (linear), then verify each chunk and split further if needed.
    sizes = [len(slice_pages(data, i, i)) for i in range(total)]
    chunks: list[tuple[int, int, bytes]] = []
    start, running = 0, 0
    for i, size in enumerate(sizes):
        if running and running + size > max_bytes * 0.9:
            chunks.append((start, i - 1, b""))
            start, running = i, 0
        running += size
    chunks.append((start, total - 1, b""))

    result: list[tuple[int, int, bytes]] = []
    for c_start, c_end, _ in chunks:
        chunk = slice_pages(data, c_start, c_end)
        if len(chunk) > max_bytes and c_end > c_start:
            mid = (c_start + c_end) // 2
            for s, e in ((c_start, mid), (mid + 1, c_end)):
                result.extend(
                    (s + a, s + b, piece) for a, b, piece in split_by_size(slice_pages(data, s, e), max_bytes)
                )
        else:
            result.append((c_start, c_end, chunk))
    return result
