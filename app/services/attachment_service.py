"""Shared attachment processing.

Both the ticket and email flows need the same handling for uploaded files:
save each one, extract its text (pdfplumber for PDFs, OCR for images), produce
a PII-redacted copy of images, and later mask each file's extracted text for
display. This module centralises that so the orchestrators stay small and the
behaviour never diverges between the two flows.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.exceptions import ImageExtractionError, PDFExtractionError
from app.logging_config import get_logger
from app.models.schemas import Attachment, AttachmentKind
from app.services.image_extraction_service import ImageExtractionService
from app.services.pdf_extraction_service import PDFExtractionService
from app.services.pii_masking_service import PIIMaskingService
from app.services.storage_service import StorageService

logger = get_logger(__name__)


@dataclass(frozen=True)
class UploadedFile:
    """A normalised in-memory representation of an uploaded file."""

    filename: str
    content_type: str | None
    content: bytes


class AttachmentProcessor:
    """Saves uploads, extracts their text, and redacts/masks PII."""

    def __init__(
        self,
        image_extraction_service: ImageExtractionService,
        pdf_extraction_service: PDFExtractionService,
        pii_masking_service: PIIMaskingService,
        storage_service: StorageService,
    ) -> None:
        self._image_extraction = image_extraction_service
        self._pdf_extraction = pdf_extraction_service
        self._pii_masking = pii_masking_service
        self._storage = storage_service

    def process_files(self, files: list[UploadedFile]) -> list[Attachment]:
        """Save and extract text from every uploaded file."""
        return [self._process_file(file) for file in files]

    @staticmethod
    def combined_extracted_text(attachments: list[Attachment]) -> str:
        """Concatenate the extracted text of all attachments."""
        chunks = [
            f"[Attachment: {a.filename}]\n{a.extracted_text}"
            for a in attachments
            if a.extracted_text and a.extracted_text.strip()
        ]
        return "\n\n".join(chunks)

    def mask_attachments(self, attachments: list[Attachment]) -> None:
        """Populate each attachment's ``masked_text`` from its extracted text."""
        for attachment in attachments:
            if attachment.extracted_text and attachment.extracted_text.strip():
                attachment.masked_text = self._pii_masking.mask(
                    attachment.extracted_text
                )

    # --------------------------------------------------------------- internals

    def _process_file(self, file: UploadedFile) -> Attachment:
        """Save one upload and extract its text based on its type."""
        _, url = self._storage.save(file.filename, file.content)

        kind = AttachmentKind.OTHER
        extracted: str | None = None
        redacted_url: str | None = None

        if self._pdf_extraction.is_pdf(file.filename, file.content_type):
            kind = AttachmentKind.PDF
            try:
                extracted = self._pdf_extraction.extract_text(
                    file.filename, file.content
                )
            except PDFExtractionError as exc:
                extracted = f"[Could not extract PDF text: {exc.message}]"
        elif self._image_extraction.is_image(file.filename, file.content_type):
            kind = AttachmentKind.IMAGE
            try:
                extracted = self._image_extraction.extract_text(
                    file.filename, file.content
                )
            except ImageExtractionError as exc:
                extracted = f"[Could not extract image text: {exc.message}]"
            # Best-effort visual redaction so the saved image hides PII.
            redacted_url = self._save_redacted_image(file)
        else:
            logger.info("Saved unsupported attachment type: %s", file.filename)

        return Attachment(
            filename=file.filename,
            content_type=file.content_type,
            kind=kind,
            url=url,
            redacted_url=redacted_url,
            extracted_text=extracted or None,
            masked_text=None,
        )

    def _save_redacted_image(self, file: UploadedFile) -> str | None:
        """Redact PII in an image and save the redacted copy; return its URL."""
        redacted_bytes = self._pii_masking.redact_image(file.content)
        if not redacted_bytes:
            return None
        stem = Path(file.filename).stem or "image"
        _, redacted_url = self._storage.save(f"redacted_{stem}.png", redacted_bytes)
        return redacted_url
