"""Tesseract OCR for scanned PDFs and images (Hebrew + English by default).

Pages are rendered and recognised one at a time (bounded memory) in a worker
thread so the event loop stays responsive, with a per-page timeout and a
progress callback that the pipeline uses as its heartbeat.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, Optional

import pytesseract
from pdf2image import convert_from_path, pdfinfo_from_path

from app.core.config import settings

logger = logging.getLogger(__name__)

ProgressCallback = Optional[Callable[[int, int], Awaitable[None]]]
PAGE_BREAK = "\n\n--- Page Break ---\n\n"
PAGE_TIMEOUT_SECONDS = 180


class TesseractOCRService:
    def _languages(self) -> str:
        return settings.TESSERACT_LANGUAGES or "heb+eng"

    def _get_pdf_page_count(self, pdf_path: str) -> int:
        try:
            info = pdfinfo_from_path(pdf_path)
            return int(info.get("Pages") or 0)
        except Exception as e:
            logger.error("Failed to inspect PDF page count: %s", type(e).__name__)
            return 0

    def _ocr_pdf_page(self, pdf_path: str, page_number: int) -> str:
        pages = convert_from_path(
            pdf_path,
            dpi=int(settings.OCR_DPI or 200),
            first_page=page_number,
            last_page=page_number,
            thread_count=1,
        )
        if not pages:
            return ""
        image = pages[0]
        try:
            return pytesseract.image_to_string(image, lang=self._languages(), timeout=PAGE_TIMEOUT_SECONDS)
        finally:
            image.close()

    async def extract_text_from_scanned_pdf(self, local_path: str, on_progress: ProgressCallback = None) -> Dict[str, Any]:
        page_count = self._get_pdf_page_count(local_path)
        if page_count == 0:
            from app.services.ocr import OCRError

            raise OCRError("unreadable_pdf", "Could not read pages from the PDF.")

        texts: list[str] = []
        failed_pages = 0
        for page_number in range(1, page_count + 1):
            try:
                texts.append(await asyncio.to_thread(self._ocr_pdf_page, local_path, page_number))
            except Exception as e:  # one bad page must not lose the whole document
                failed_pages += 1
                logger.warning("OCR failed on page %s/%s: %s", page_number, page_count, type(e).__name__)
                texts.append("")
            if on_progress:
                await on_progress(page_number, page_count)

        return {"text": PAGE_BREAK.join(texts), "page_count": page_count, "ocr": True, "failed_pages": failed_pages}

    def _ocr_image_frames(self, local_path: str) -> list[str]:
        from PIL import Image, ImageSequence

        texts: list[str] = []
        with Image.open(local_path) as img:
            for frame in ImageSequence.Iterator(img):
                page = frame.convert("RGB")
                try:
                    texts.append(pytesseract.image_to_string(page, lang=self._languages(), timeout=PAGE_TIMEOUT_SECONDS))
                finally:
                    page.close()
        return texts

    async def extract_text_from_image(self, local_path: str, on_progress: ProgressCallback = None) -> Dict[str, Any]:
        texts = await asyncio.to_thread(self._ocr_image_frames, local_path)
        if on_progress:
            await on_progress(len(texts), len(texts))
        return {"text": PAGE_BREAK.join(texts), "page_count": len(texts), "ocr": True, "failed_pages": 0}


tesseract_ocr_service = TesseractOCRService()
