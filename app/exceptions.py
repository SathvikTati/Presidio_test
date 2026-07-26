"""Domain-specific exceptions.

These carry an HTTP status code so the API layer can translate them into
consistent responses without leaking internal detail.
"""

from __future__ import annotations


class TicketAnalyzerError(Exception):
    """Base class for all application errors."""

    status_code: int = 500

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnsupportedFileError(TicketAnalyzerError):
    """Raised when an unsupported attachment (e.g. an image) is uploaded."""

    status_code = 415


class PDFExtractionError(TicketAnalyzerError):
    """Raised when a PDF cannot be parsed."""

    status_code = 422


class ImageExtractionError(TicketAnalyzerError):
    """Raised when OCR on an image attachment fails."""

    status_code = 422


class OllamaError(TicketAnalyzerError):
    """Raised when the LLM backend is unreachable or returns bad output."""

    status_code = 502


class OpenAIError(TicketAnalyzerError):
    """Raised when the OpenAI backend is unreachable or returns bad output."""

    status_code = 502
