"""Text extraction for uploaded documents.

Failures are explicit: ``OCRError`` carries a machine-readable reason that the
pipeline stores as ``documents.failure_reason`` (the UI shows it with a Retry
button). Nothing returns placeholder text that could be mistaken for content.
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from pathlib import Path
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

ProgressCallback = Optional[Callable[[int, int], Awaitable[None]]]
PAGE_BREAK = "\n\n--- Page Break ---\n\n"
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".log"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}


class OCRError(Exception):
    def __init__(self, reason: str, message: str = ""):
        self.reason = reason
        super().__init__(message or reason)


def detect_language(text: str) -> str:
    """'he', 'en' or 'mixed', from the script mix of the first 20k characters."""
    sample = (text or "")[:20000]
    hebrew = sum(1 for ch in sample if "֐" <= ch <= "׿")
    latin = sum(1 for ch in sample if ("a" <= ch.lower() <= "z"))
    letters = hebrew + latin
    if letters == 0:
        return "unknown"
    if hebrew / letters >= 0.6:
        return "he"
    if latin / letters >= 0.85:
        return "en"
    return "mixed"


class OCRService:
    def _looks_like_corrupted_pdf_text(self, text: str, page_count: int) -> bool:
        """Detect PDFs whose embedded Hebrew text layer is broken/mirrored, so OCR is needed
        even though plenty of characters were extracted."""
        stripped = (text or "").strip()
        if not stripped:
            return True
        sample = stripped[: min(len(stripped), 8000)]
        total_chars = max(1, len(sample))
        hebrew_chars = sum(1 for ch in sample if "֐" <= ch <= "׿")
        armenian_artifacts = sum(1 for ch in sample if "԰" <= ch <= "֏")
        control_artifacts = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\r\t\f")
        repeated_phrases = 0
        words = [word for word in sample.split() if len(word) >= 5]
        if words:
            counts = Counter(words)
            repeated_phrases = sum(1 for _, count in counts.most_common(12) if count >= max(4, page_count + 1))
        artifact_ratio = (armenian_artifacts + control_artifacts) / total_chars
        return hebrew_chars >= 20 and (artifact_ratio >= 0.01 or repeated_phrases >= 3)

    # ── Format handlers (sync; run in a thread) ──────────────────────
    def _read_text_file(self, path: Path) -> str:
        raw = path.read_bytes()
        for encoding in ("utf-8-sig", "cp1255", "latin-1"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise OCRError("unreadable_text", "Could not decode the text file.")

    def _read_pdf_text_layer(self, path: Path) -> tuple[str, int]:
        try:
            from pypdf import PdfReader  # maintained successor of PyPDF2
        except ImportError:  # pragma: no cover
            from PyPDF2 import PdfReader
        reader = PdfReader(str(path))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                raise OCRError("encrypted_pdf", "The PDF is password-protected.")
        parts = [(page.extract_text() or "") for page in reader.pages]
        text = PAGE_BREAK.join(parts)

        from app.services.pdf_text import (
            extract_rtl_aware_text,
            misorder_score,
            text_layer_is_fragmented,
            text_layer_is_misordered,
        )

        fragmented = text_layer_is_fragmented(text)
        if fragmented or text_layer_is_misordered(text):
            # Plain extraction failed on this PDF's Hebrew: one letter per line (Chrome/Google
            # Docs "Print to PDF") or numbers torn out of their sentences (visual-order runs).
            # Rebuild lines from glyph positions and keep the result only if it is better.
            rebuilt = extract_rtl_aware_text(reader, PAGE_BREAK)
            if (
                rebuilt
                and not text_layer_is_fragmented(rebuilt[0])
                and len(rebuilt[0].strip()) >= len(text.strip()) * 0.5
                and (fragmented or misorder_score(rebuilt[0]) < misorder_score(text) / 2)
            ):
                logger.info(
                    "PDF text layer was %s; rebuilt it from glyph positions.",
                    "fragmented" if fragmented else "out of order",
                )
                return rebuilt
        return text, len(parts)

    def _read_docx(self, path: Path) -> str:
        from docx import Document

        doc = Document(str(path))
        parts = [para.text for para in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells))
        for section in doc.sections:
            for block in (section.header, section.footer):
                parts.extend(p.text for p in block.paragraphs if p.text.strip())
        return "\n".join(parts)

    async def extract_text_from_file(self, file_path: str, on_progress: ProgressCallback = None) -> dict:
        """Return ``{"text", "language", "page_count", "ocr", "failed_pages"}`` or raise OCRError."""
        from app.services.file_processor import FileProcessor

        try:
            local_path = await FileProcessor.get_processing_file_path_async(file_path)
        except FileNotFoundError:
            raise OCRError("file_missing", "The stored file could not be found.")

        try:
            path = Path(local_path)
            if not path.is_file():
                raise OCRError("file_missing", "The stored file could not be found.")
            ext = path.suffix.lower()
            result: dict

            if ext in TEXT_EXTENSIONS:
                text = await asyncio.to_thread(self._read_text_file, path)
                result = {"text": text, "page_count": 1, "ocr": False, "failed_pages": 0}
            elif ext == ".pdf":
                from app.services.ocr_engine import tesseract_ocr_service

                try:
                    text, page_count = await asyncio.to_thread(self._read_pdf_text_layer, path)
                except OCRError:
                    raise
                except Exception as e:
                    logger.info("PDF text layer unreadable (%s); using OCR.", type(e).__name__)
                    text, page_count = "", 0
                from app.services.pdf_text import text_layer_is_fragmented

                threshold = max(200, page_count * 100)
                if (
                    len(text.strip()) < threshold
                    or self._looks_like_corrupted_pdf_text(text, page_count)
                    or text_layer_is_fragmented(text)  # could not be rebuilt: read the pages instead
                ):
                    result = await tesseract_ocr_service.extract_text_from_scanned_pdf(str(path), on_progress)
                else:
                    result = {"text": text, "page_count": page_count, "ocr": False, "failed_pages": 0}
            elif ext == ".docx":
                try:
                    text = await asyncio.to_thread(self._read_docx, path)
                except Exception as e:
                    raise OCRError("unreadable_docx", f"Could not read the Word document ({type(e).__name__}).")
                result = {"text": text, "page_count": max(1, len(text) // 3000), "ocr": False, "failed_pages": 0}
            elif ext in IMAGE_EXTENSIONS:
                from app.services.ocr_engine import tesseract_ocr_service

                result = await tesseract_ocr_service.extract_text_from_image(str(path), on_progress)
            elif ext == ".doc":
                raise OCRError("unsupported_doc", "Legacy .doc files are not supported. Save as DOCX or PDF and upload again.")
            else:
                raise OCRError("unsupported_format", f"Unsupported file type: {ext or 'unknown'}")

            if not (result.get("text") or "").strip():
                raise OCRError("no_text_extracted", "No readable text was found in the document.")
            result["language"] = detect_language(result["text"])
            return result
        finally:
            FileProcessor.cleanup_temp_file(local_path)

    async def extract_text(self, file_path: str, language: Optional[str] = None) -> dict:
        return await self.extract_text_from_file(file_path)


ocr_service = OCRService()
