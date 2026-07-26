"""Application configuration.

All tunables live here and can be overridden via environment variables so the
service can be configured per-environment without code changes.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, populated from environment variables.

    Environment variables are read with the ``TICKET_`` prefix, e.g.
    ``TICKET_OLLAMA_MODEL=llama3.1:8b``.
    """

    model_config = SettingsConfigDict(
        env_prefix="TICKET_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Application ---
    app_name: str = "AI Ticket Analyzer"
    log_level: str = "INFO"

    # --- LLM provider selection ---
    # Which LLM the app uses for classification and email analysis:
    # "ollama" (local) or "openai" (hosted). If "openai" is selected but no API
    # key is configured, the app falls back to Ollama.
    llm_provider: str = Field(default="ollama")

    @property
    def provider(self) -> str:
        """Normalised provider name ('ollama' or 'openai')."""
        value = (self.llm_provider or "ollama").strip().lower()
        return value if value in {"ollama", "openai"} else "ollama"

    # --- Ollama ---
    ollama_base_url: str = Field(default="http://localhost:11434")
    ollama_model: str = Field(default="llama3.1:8b")
    ollama_temperature: float = Field(default=0.0)
    ollama_timeout_seconds: float = Field(default=120.0)

    # --- OpenAI (optional second provider for email comparison) ---
    # Leave the API key blank to disable OpenAI entirely; the email flow then
    # runs Ollama only.
    openai_api_key: str = Field(default="")
    openai_model: str = Field(default="gpt-4o-mini")
    # Optional base-URL override (e.g. Azure OpenAI or a proxy). Blank = default.
    openai_base_url: str = Field(default="")
    openai_temperature: float = Field(default=0.0)
    openai_timeout_seconds: float = Field(default=60.0)
    # OpenAI is a HOSTED API, so by default it only ever receives MASKED text.
    # Set this true only if you knowingly accept sending raw PII to OpenAI.
    openai_allow_unmasked: bool = Field(default=False)

    @property
    def openai_enabled(self) -> bool:
        """True when an OpenAI API key is configured."""
        return bool(self.openai_api_key.strip())

    # --- Validation ---
    # A ticket needs at least this many meaningful words to be processed.
    min_meaningful_words: int = Field(default=5)

    # --- PII masking ---
    # Presidio recognises these entities; each maps to a placeholder token.
    presidio_language: str = Field(default="en")
    # Path to the editable JSON that defines entities, placeholders and custom
    # regex recognizers. Relative paths resolve from the project root.
    pii_patterns_file: str = Field(default="pii_patterns.json")

    # --- Prompts ---
    # Path to the editable JSON that holds the LLM prompt templates. Relative
    # paths resolve from the project root.
    prompts_file: str = Field(default="prompts.json")

    # --- Uploads ---
    max_upload_bytes: int = Field(default=10 * 1024 * 1024)  # 10 MB per file
    # Directory where uploaded attachments are persisted (relative to project
    # root unless an absolute path is given).
    uploads_dir: str = Field(default="uploads")

    # --- Image OCR ---
    # Extract text from image attachments (PNG/JPG/JPEG) with Tesseract.
    enable_image_ocr: bool = Field(default=True)
    # Optional explicit path to the tesseract binary; leave blank to use PATH.
    tesseract_cmd: str = Field(default="")

    # --- PDF OCR fallback ---
    # OCR pages of a PDF that have no (or too little) extractable text - i.e.
    # scanned documents and image-only pages.
    enable_pdf_ocr: bool = Field(default=True)
    # A page whose text layer has fewer characters than this is treated as
    # image-only and sent through OCR.
    pdf_ocr_min_chars: int = Field(default=15)
    # Render resolution (DPI) used when rasterising a PDF page for OCR.
    pdf_ocr_dpi: int = Field(default=200)


@lru_cache
def get_settings() -> Settings:
    """Return a cached ``Settings`` instance (one per process)."""
    return Settings()
