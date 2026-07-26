"""Ticket orchestration.

Wires the services into the full pipeline and enforces the ordering guarantees
from the requirements:

1. Save every attachment and extract its text (PDF text + image OCR).
2. Append extracted text to the ticket text - the ticket text and any
   attachment can each carry the information needed for classification.
3. Validate the combined text; reject trivial / insufficient tickets.
4. Mask PII with Presidio.
5. Classify the *masked* combined text with the LLM.

Raw files and images are never sent to the LLM; only masked text is.
"""

from __future__ import annotations

from app.logging_config import get_logger
from app.models.schemas import AnalyzeResponse
from app.services.attachment_service import AttachmentProcessor, UploadedFile
from app.services.pii_masking_service import PIIMaskingService
from app.services.prompt_service import PromptService
from app.services.validation_service import ValidationService

logger = get_logger(__name__)

__all__ = ["TicketService", "UploadedFile"]


class TicketService:
    """Coordinates extraction, validation, masking and classification.

    ``llm`` is the active provider (Ollama or OpenAI); both expose the same
    ``classify()`` interface, so this service is provider-agnostic.
    """

    def __init__(
        self,
        validation_service: ValidationService,
        attachment_processor: AttachmentProcessor,
        pii_masking_service: PIIMaskingService,
        prompt_service: PromptService,
        llm,
    ) -> None:
        self._validation = validation_service
        self._attachments = attachment_processor
        self._pii_masking = pii_masking_service
        self._prompt = prompt_service
        self._llm = llm

    def analyze(
        self, ticket_text: str, files: list[UploadedFile]
    ) -> AnalyzeResponse:
        """Run the full analysis pipeline for one ticket.

        Raises:
            OllamaError: If classification fails.
        """
        original_text = ticket_text or ""

        # --- 1 & 2. Save attachments, extract text, append to the ticket. ---
        attachments = self._attachments.process_files(files)
        extracted_text = self._attachments.combined_extracted_text(attachments)
        combined_text = _combine(original_text, extracted_text)

        # --- 3. Validate the combined text. ---
        validation = self._validation.validate(combined_text)
        if not validation.is_valid:
            logger.info("Ticket rejected during validation.")
            self._attachments.mask_attachments(attachments)
            return AnalyzeResponse(
                processable=False,
                message=validation.reason,
                original_text=original_text,
                extracted_text=extracted_text or None,
                masked_text=None,
                attachments=attachments,
                classification=None,
            )

        # --- 4. Mask PII. Nothing beyond this point sees raw text. ---
        masked_text = self._pii_masking.mask(combined_text)
        self._attachments.mask_attachments(attachments)

        # --- 5. Classify the masked text with the selected LLM. ---
        system_prompt = self._prompt.build_system_prompt()
        user_prompt = self._prompt.build_user_prompt(masked_text)
        classification = self._llm.classify(system_prompt, user_prompt)

        logger.info(
            "Ticket classified by %s: category=%s priority=%s team=%s",
            self._llm.name,
            classification.category.value,
            classification.priority.value,
            classification.assigned_team.value,
        )

        return AnalyzeResponse(
            processable=True,
            message="Ticket analyzed successfully.",
            original_text=original_text,
            extracted_text=extracted_text or None,
            masked_text=masked_text,
            attachments=attachments,
            classification=classification,
        )


def _combine(text: str, extracted: str) -> str:
    """Join ticket text with extracted attachment text."""
    if not extracted:
        return text
    return f"{text}\n\n{extracted}" if text.strip() else extracted
