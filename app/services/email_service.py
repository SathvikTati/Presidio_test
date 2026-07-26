"""Email orchestration.

Runs the same body + attachments pipeline as tickets (save, extract, validate,
mask), then analyses the email with the **selected LLM provider** (Ollama or
OpenAI, chosen via ``TICKET_LLM_PROVIDER``) on both the masked and the raw text,
so the effect of masking can be compared. A judge call then decides whether
masking preserved the context.

Privacy rule for the unmasked pass:

* Local provider (Ollama)  - always run unmasked (raw PII stays on-box).
* Hosted provider (OpenAI) - run unmasked only if ``openai_allow_unmasked`` is
  set, since it would otherwise send raw PII to a hosted API.

A single failed call is caught so it never sinks the whole request.
"""

from __future__ import annotations

from app.config import Settings
from app.exceptions import TicketAnalyzerError
from app.logging_config import get_logger
from app.models.schemas import AnalysisResult, EmailAnalyzeResponse
from app.services.attachment_service import AttachmentProcessor, UploadedFile
from app.services.pii_masking_service import PIIMaskingService
from app.services.prompt_service import PromptService
from app.services.validation_service import ValidationService

logger = get_logger(__name__)


class EmailService:
    """Coordinates extraction, validation, masking and provider analysis.

    ``llm`` is the active provider (Ollama or OpenAI); both expose the same
    ``analyze_email()`` / ``judge_analyses()`` interface.
    """

    def __init__(
        self,
        settings: Settings,
        validation_service: ValidationService,
        attachment_processor: AttachmentProcessor,
        pii_masking_service: PIIMaskingService,
        prompt_service: PromptService,
        llm,
    ) -> None:
        self._settings = settings
        self._validation = validation_service
        self._attachments = attachment_processor
        self._pii_masking = pii_masking_service
        self._prompt = prompt_service
        self._llm = llm

    def analyze(
        self, email_body: str, files: list[UploadedFile]
    ) -> EmailAnalyzeResponse:
        """Run the full email analysis pipeline with the selected provider."""
        original_text = email_body or ""

        # --- Save attachments, extract text, append to the email body. ---
        attachments = self._attachments.process_files(files)
        extracted_text = self._attachments.combined_extracted_text(attachments)
        combined_text = _combine(original_text, extracted_text)

        # --- Validate. ---
        validation = self._validation.validate(combined_text)
        if not validation.is_valid:
            logger.info("Email rejected during validation.")
            self._attachments.mask_attachments(attachments)
            return EmailAnalyzeResponse(
                processable=False,
                message=validation.reason,
                original_text=original_text,
                extracted_text=extracted_text or None,
                masked_text=None,
                attachments=attachments,
                analyses=[],
            )

        # --- Mask PII. ---
        masked_text = self._pii_masking.mask(combined_text)
        self._attachments.mask_attachments(attachments)

        # --- Analyse (masked + unmasked) and judge. ---
        analyses = self._run_analyses(masked_text, combined_text)
        comparison = self._judge(analyses)

        return EmailAnalyzeResponse(
            processable=True,
            message="Email analyzed successfully.",
            original_text=original_text,
            extracted_text=extracted_text or None,
            masked_text=masked_text,
            attachments=attachments,
            analyses=analyses,
            comparison=comparison,
        )

    def _run_analyses(
        self, masked_text: str, raw_text: str
    ) -> list[AnalysisResult]:
        """Analyse the email on masked and (privacy-permitting) raw text."""
        system_prompt = self._prompt.build_email_system_prompt()
        llm = self._llm

        def user(text: str) -> str:
            return self._prompt.build_email_user_prompt(text)

        # Always analyse the masked text.
        plan: list[tuple[str, bool, str]] = [
            (f"{llm.display_name} · masked", True, masked_text)
        ]

        # Only send raw text to a hosted provider if explicitly allowed.
        allow_unmasked = (not llm.hosted) or self._settings.openai_allow_unmasked
        if allow_unmasked:
            plan.append((f"{llm.display_name} · unmasked", False, raw_text))
        else:
            logger.info(
                "Skipping unmasked analysis: provider '%s' is hosted and "
                "openai_allow_unmasked is false.",
                llm.name,
            )

        results: list[AnalysisResult] = []
        for label, masked, text in plan:
            logger.info("Email analysis: %s", label)
            try:
                analysis = llm.analyze_email(system_prompt, user(text))
            except TicketAnalyzerError as exc:
                logger.warning("Analysis '%s' failed: %s", label, exc.message)
                continue
            results.append(
                AnalysisResult(
                    label=label,
                    provider=llm.name,
                    model=llm.model,
                    masked=masked,
                    analysis=analysis,
                )
            )

        if not results:
            raise TicketAnalyzerError(
                "Email analysis failed. Check that the selected LLM provider "
                f"('{llm.name}') is running and reachable."
            )
        return results

    def _judge(self, analyses: list[AnalysisResult]):
        """Ask the LLM whether masking preserved the context. None on failure.

        Judging is safe with the selected provider: unmasked summaries (which
        contain PII) only exist when the unmasked pass was allowed to run, so no
        PII reaches a hosted provider that wasn't already opted in.
        """
        if len(analyses) < 2:
            return None
        try:
            system_prompt = self._prompt.build_email_judge_system_prompt()
            user_prompt = self._prompt.build_email_judge_user_prompt(analyses)
            logger.info("Judging %d analyses with %s.", len(analyses), self._llm.name)
            return self._llm.judge_analyses(system_prompt, user_prompt)
        except TicketAnalyzerError as exc:
            logger.warning("Judge step failed: %s", exc.message)
            return None


def _combine(text: str, extracted: str) -> str:
    """Join email body with extracted attachment text."""
    if not extracted:
        return text
    return f"{text}\n\n{extracted}" if text.strip() else extracted
