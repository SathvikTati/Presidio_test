"""PDF text extraction using pdfplumber, with an OCR fallback.

``pdfplumber`` only recovers a PDF's *text layer*. Scanned documents and pages
whose content is really an embedded image have no text layer, so
``extract_text()`` returns nothing. For those pages we rasterise the page with
PyMuPDF and run the same Tesseract OCR used for image attachments, so text
inside images-in-PDFs is captured too.
"""

from __future__ import annotations

import io

import fitz  # PyMuPDF
import pdfplumber

from app.config import Settings
from app.exceptions import ImageExtractionError, PDFExtractionError
from app.logging_config import get_logger
from app.services.image_extraction_service import ImageExtractionService

logger = get_logger(__name__)

_PDF_EXTENSION = ".pdf"
_PDF_CONTENT_TYPE = "application/pdf"


class PDFExtractionService:
    """Extracts plain text from PDF attachments, OCR'ing image-only pages."""

    def __init__(
        self,
        settings: Settings,
        image_extraction_service: ImageExtractionService,
    ) -> None:
        self._ocr = image_extraction_service
        self._enable_pdf_ocr = settings.enable_pdf_ocr and settings.enable_image_ocr
        self._min_chars = settings.pdf_ocr_min_chars
        self._dpi = settings.pdf_ocr_dpi

    @staticmethod
    def is_pdf(filename: str, content_type: str | None) -> bool:
        """Return True if the upload appears to be a PDF."""
        lower_name = (filename or "").lower()
        if lower_name.endswith(_PDF_EXTENSION):
            return True
        return bool(content_type) and content_type.lower() == _PDF_CONTENT_TYPE

    def extract_text(self, filename: str, content: bytes) -> str:
        """Extract and return concatenated text from a single PDF.

        Each page is first read via pdfplumber's text layer. Pages with little
        or no text (scanned / image-only) are rasterised and OCR'd as a
        fallback when PDF OCR is enabled.

        Args:
            filename: Original filename, used only for logging.
            content: Raw PDF bytes.

        Returns:
            The extracted text (may be empty if nothing is recoverable).

        Raises:
            PDFExtractionError: If the PDF cannot be opened or parsed.
        """
        try:
            pages_text: list[str] = []
            ocr_pages = 0
            with pdfplumber.open(io.BytesIO(content)) as pdf:
                for page_number, page in enumerate(pdf.pages, start=1):
                    page_text = (page.extract_text() or "").strip()

                    needs_ocr = (
                        self._enable_pdf_ocr
                        and len(page_text) < self._min_chars
                        and bool(page.images)
                    )
                    if needs_ocr:
                        ocr_text = self._ocr_page(content, page_number - 1, filename)
                        if len(ocr_text) > len(page_text):
                            page_text = ocr_text
                            ocr_pages += 1

                    if page_text:
                        pages_text.append(page_text)
                    logger.debug(
                        "Page %d of %s: %d chars%s",
                        page_number,
                        filename,
                        len(page_text),
                        " (OCR)" if needs_ocr else "",
                    )
        except PDFExtractionError:
            raise
        except Exception as exc:  # pdfplumber raises a variety of errors
            logger.exception("Failed to extract text from PDF %s", filename)
            raise PDFExtractionError(
                f"Could not extract text from PDF '{filename}'. "
                "The file may be corrupt or password-protected."
            ) from exc

        text = "\n\n".join(pages_text)
        logger.info(
            "Extracted %d chars from PDF %s (%d page(s) with text, %d via OCR).",
            len(text),
            filename,
            len(pages_text),
            ocr_pages,
        )
        return text

    def _ocr_page(self, content: bytes, page_index: int, filename: str) -> str:
        """Rasterise one PDF page to a PNG and OCR it. Never raises."""
        try:
            with fitz.open(stream=content, filetype="pdf") as doc:
                page = doc[page_index]
                pixmap = page.get_pixmap(dpi=self._dpi)
                png_bytes = pixmap.tobytes("png")
            text = self._ocr.extract_text(
                f"{filename}#page{page_index + 1}", png_bytes
            )
            logger.info(
                "OCR recovered %d chars from image-only page %d of %s.",
                len(text),
                page_index + 1,
                filename,
            )
            return text
        except ImageExtractionError as exc:
            logger.warning(
                "OCR fallback failed for page %d of %s: %s",
                page_index + 1,
                filename,
                exc.message,
            )
            return ""
        except Exception:  # noqa: BLE001 - OCR is best-effort, never fatal
            logger.exception(
                "Unexpected error OCR'ing page %d of %s.",
                page_index + 1,
                filename,
            )
            return ""
