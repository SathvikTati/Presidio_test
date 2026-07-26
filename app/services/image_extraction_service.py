"""Image OCR text extraction using Tesseract (via pytesseract).

Image attachments (PNG/JPG/JPEG) are supported by extracting their text
*locally* with OCR. The extracted text then flows through the same PII-masking
step as every other input, so the raw image is **never** sent to the LLM - only
the masked text derived from it is.
"""

from __future__ import annotations

import io

import pytesseract
from PIL import Image, UnidentifiedImageError

from app.config import Settings
from app.exceptions import ImageExtractionError
from app.logging_config import get_logger

logger = get_logger(__name__)

_IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg"})
_IMAGE_CONTENT_TYPES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/jpg"}
)


class ImageExtractionService:
    """Detects image attachments and extracts their text via OCR."""

    def __init__(self, settings: Settings) -> None:
        self._enabled = settings.enable_image_ocr
        if settings.tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd

    @staticmethod
    def is_image(filename: str, content_type: str | None) -> bool:
        """Return True if the upload appears to be a supported image."""
        lower_name = (filename or "").lower()
        if any(lower_name.endswith(ext) for ext in _IMAGE_EXTENSIONS):
            return True
        return bool(content_type) and content_type.lower() in _IMAGE_CONTENT_TYPES

    def extract_text(self, filename: str, content: bytes) -> str:
        """OCR a single image and return the recognised text.

        Args:
            filename: Original filename, used only for logging.
            content: Raw image bytes.

        Returns:
            The recognised text (may be empty if the image has no legible text).

        Raises:
            ImageExtractionError: If OCR is disabled, the bytes are not a valid
                image, or Tesseract is unavailable.
        """
        if not self._enabled:
            raise ImageExtractionError(
                "Image OCR is disabled. Set TICKET_ENABLE_IMAGE_OCR=true to "
                "enable it."
            )

        try:
            with Image.open(io.BytesIO(content)) as img:
                # Convert to RGB so PNGs with alpha / palettes OCR cleanly.
                text = pytesseract.image_to_string(img.convert("RGB"))
        except UnidentifiedImageError as exc:
            raise ImageExtractionError(
                f"'{filename}' is not a readable image file."
            ) from exc
        except pytesseract.TesseractNotFoundError as exc:
            logger.error("Tesseract binary not found on PATH.")
            raise ImageExtractionError(
                "The Tesseract OCR engine is not installed. Install it "
                "(e.g. `brew install tesseract`) or set TICKET_TESSERACT_CMD."
            ) from exc
        except Exception as exc:  # noqa: BLE001 - surface any OCR failure
            logger.exception("OCR failed for image %s", filename)
            raise ImageExtractionError(
                f"Could not extract text from image '{filename}'."
            ) from exc

        text = text.strip()
        logger.info("OCR extracted %d chars from image %s.", len(text), filename)
        return text
