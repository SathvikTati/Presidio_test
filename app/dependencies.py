"""Dependency-injection providers.

Each service is constructed once (``lru_cache``) and injected into the routes
via FastAPI's ``Depends``. Constructing the heavy services (Presidio) lazily and
caching them keeps request latency low while keeping the wiring explicit and
easy to override in tests.
"""

from __future__ import annotations

from functools import lru_cache

from app.config import Settings, get_settings
from app.logging_config import get_logger
from app.services.attachment_service import AttachmentProcessor
from app.services.email_service import EmailService
from app.services.image_extraction_service import ImageExtractionService
from app.services.ollama_service import OllamaService
from app.services.openai_service import OpenAIService
from app.services.pdf_extraction_service import PDFExtractionService
from app.services.pii_masking_service import PIIMaskingService
from app.services.prompt_service import PromptService
from app.services.storage_service import StorageService
from app.services.ticket_service import TicketService
from app.services.validation_service import ValidationService

logger = get_logger(__name__)


@lru_cache
def get_validation_service() -> ValidationService:
    return ValidationService(get_settings())


@lru_cache
def get_image_extraction_service() -> ImageExtractionService:
    return ImageExtractionService(get_settings())


@lru_cache
def get_storage_service() -> StorageService:
    return StorageService(get_settings())


@lru_cache
def get_pdf_extraction_service() -> PDFExtractionService:
    return PDFExtractionService(get_settings(), get_image_extraction_service())


@lru_cache
def get_pii_masking_service() -> PIIMaskingService:
    return PIIMaskingService(get_settings())


@lru_cache
def get_prompt_service() -> PromptService:
    return PromptService(get_settings())


@lru_cache
def get_ollama_service() -> OllamaService:
    return OllamaService(get_settings())


@lru_cache
def get_openai_service() -> OpenAIService:
    return OpenAIService(get_settings())


@lru_cache
def get_llm_provider():
    """Return the active LLM provider selected by ``TICKET_LLM_PROVIDER``.

    Falls back to Ollama if OpenAI is selected but has no API key configured.
    Both providers expose the same interface (classify / analyze_email /
    judge_analyses / name / model), so callers are provider-agnostic.
    """
    settings = get_settings()
    if settings.provider == "openai":
        openai = get_openai_service()
        if openai.enabled:
            logger.info("LLM provider: OpenAI (model=%s).", openai.model)
            return openai
        logger.warning(
            "TICKET_LLM_PROVIDER=openai but no API key is set; "
            "falling back to Ollama."
        )
    ollama = get_ollama_service()
    logger.info("LLM provider: Ollama (model=%s).", ollama.model)
    return ollama


@lru_cache
def get_attachment_processor() -> AttachmentProcessor:
    """Shared file save/extract/redact/mask pipeline for tickets and emails."""
    return AttachmentProcessor(
        image_extraction_service=get_image_extraction_service(),
        pdf_extraction_service=get_pdf_extraction_service(),
        pii_masking_service=get_pii_masking_service(),
        storage_service=get_storage_service(),
    )


@lru_cache
def get_ticket_service() -> TicketService:
    """Assemble the ticket orchestrator from its cached dependencies."""
    return TicketService(
        validation_service=get_validation_service(),
        attachment_processor=get_attachment_processor(),
        pii_masking_service=get_pii_masking_service(),
        prompt_service=get_prompt_service(),
        llm=get_llm_provider(),
    )


@lru_cache
def get_email_service() -> EmailService:
    """Assemble the email orchestrator from its cached dependencies."""
    return EmailService(
        settings=get_settings(),
        validation_service=get_validation_service(),
        attachment_processor=get_attachment_processor(),
        pii_masking_service=get_pii_masking_service(),
        prompt_service=get_prompt_service(),
        llm=get_llm_provider(),
    )


def warm_up() -> None:
    """Eagerly build heavy singletons at startup (e.g. Presidio)."""
    get_ticket_service()
    get_email_service()


def get_app_settings() -> Settings:
    """FastAPI dependency returning the app settings."""
    return get_settings()
