"""HTTP routes for the Ticket & Email Analyzer."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.config import Settings
from app.dependencies import (
    get_app_settings,
    get_email_service,
    get_ticket_service,
)
from app.exceptions import UnsupportedFileError
from app.logging_config import get_logger
from app.models.schemas import AnalyzeResponse, EmailAnalyzeResponse
from app.services.attachment_service import UploadedFile
from app.services.email_service import EmailService
from app.services.ticket_service import TicketService

logger = get_logger(__name__)

router = APIRouter()


async def _read_uploads(
    files: list[UploadFile] | None, settings: Settings
) -> list[UploadedFile]:
    """Read multipart uploads into memory, enforcing the per-file size limit."""
    uploaded: list[UploadedFile] = []
    for upload in files or []:
        # Skip the empty "phantom" part some clients send for an empty field.
        if not upload or not upload.filename:
            continue
        content = await upload.read()
        if len(content) > settings.max_upload_bytes:
            raise UnsupportedFileError(
                f"Attachment '{upload.filename}' exceeds the "
                f"{settings.max_upload_bytes // (1024 * 1024)} MB limit."
            )
        uploaded.append(
            UploadedFile(
                filename=upload.filename,
                content_type=upload.content_type,
                content=content,
            )
        )
        await upload.close()
    return uploaded


@router.get("/health", tags=["system"], summary="Liveness probe")
def health(settings: Settings = Depends(get_app_settings)) -> dict[str, str]:
    """Return basic service status and the configured model."""
    return {"status": "ok", "model": settings.ollama_model}


@router.post(
    "/analyze",
    response_model=AnalyzeResponse,
    tags=["tickets"],
    summary="Analyze and classify a support ticket",
)
async def analyze(
    ticket_text: str = Form(
        ..., description="The support ticket text (mandatory)."
    ),
    files: list[UploadFile] | None = File(
        default=None,
        description="Optional attachments. PDFs are parsed and images are "
        "OCR'd; both are saved and their text is masked before the LLM.",
    ),
    settings: Settings = Depends(get_app_settings),
    ticket_service: TicketService = Depends(get_ticket_service),
) -> AnalyzeResponse:
    """Analyze a support ticket.

    Accepts multipart form data with mandatory ``ticket_text`` and optional
    ``files``. Attachments are saved to the uploads folder; PDF text is
    extracted and image text is OCR'd, then appended to the ticket. PII is
    masked before the (masked-only) text is classified by the LLM.
    """
    uploaded = await _read_uploads(files, settings)
    logger.info(
        "Received /analyze request: %d char(s) of text, %d attachment(s).",
        len(ticket_text or ""),
        len(uploaded),
    )
    return ticket_service.analyze(ticket_text=ticket_text, files=uploaded)


@router.post(
    "/analyze-email",
    response_model=EmailAnalyzeResponse,
    tags=["emails"],
    summary="Analyze an email (summary + sentiment, masked vs unmasked)",
)
async def analyze_email(
    email_body: str = Form(..., description="The email body text (mandatory)."),
    files: list[UploadFile] | None = File(
        default=None,
        description="Optional attachments. PDFs are parsed and images are "
        "OCR'd; both are saved and their text is masked.",
    ),
    settings: Settings = Depends(get_app_settings),
    email_service: EmailService = Depends(get_email_service),
) -> EmailAnalyzeResponse:
    """Analyze an email body (+ attachments).

    Runs the same save/extract/validate/mask pipeline as tickets, then makes
    two LLM calls - one on the masked text and one on the raw text - returning
    a summary and sentiment for each so they can be compared.
    """
    uploaded = await _read_uploads(files, settings)
    logger.info(
        "Received /analyze-email request: %d char(s) of body, %d attachment(s).",
        len(email_body or ""),
        len(uploaded),
    )
    return email_service.analyze(email_body=email_body, files=uploaded)
