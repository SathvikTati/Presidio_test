"""Request/response schemas and the controlled vocabularies used by the LLM.

The enums here are the single source of truth for the allowed classification
values. They are reused both to build the LLM prompt and to validate the LLM's
JSON response, guaranteeing the API never returns an out-of-vocabulary value.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Category(str, Enum):
    """Allowed ticket categories."""

    PAYMENT = "Payment"
    LOGIN = "Login"
    ACCESS = "Access"
    BUG = "Bug"
    FEATURE_REQUEST = "Feature Request"
    PERFORMANCE = "Performance"
    DATABASE = "Database"
    INFRASTRUCTURE = "Infrastructure"
    SECURITY = "Security"
    UI = "UI"
    API = "API"
    NETWORK = "Network"
    OTHER = "Other"


class Sentiment(str, Enum):
    """Allowed sentiment values."""

    POSITIVE = "Positive"
    NEUTRAL = "Neutral"
    NEGATIVE = "Negative"


class Priority(str, Enum):
    """Allowed priority levels."""

    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"


class Team(str, Enum):
    """Allowed assignable teams."""

    SUPPORT = "Support Team"
    BACKEND = "Backend Team"
    FRONTEND = "Frontend Team"
    DEVOPS = "DevOps Team"
    DATABASE = "Database Team"
    SECURITY = "Security Team"
    NETWORK = "Network Team"


class Classification(BaseModel):
    """Structured classification returned by the LLM.

    Every field is constrained to its enum, so an invalid value raises a
    validation error rather than propagating to the API response.
    """

    category: Category
    sentiment: Sentiment
    priority: Priority
    assigned_team: Team = Field(..., alias="assigned_team")
    reason: str = Field(..., description="Short justification for the classification.")

    model_config = {"populate_by_name": True}


class AttachmentKind(str, Enum):
    """Type of a processed attachment."""

    PDF = "pdf"
    IMAGE = "image"
    OTHER = "other"


class Attachment(BaseModel):
    """A saved upload plus the text extracted from it (raw and masked)."""

    filename: str = Field(..., description="Original client filename.")
    content_type: Optional[str] = Field(
        default=None, description="Declared MIME type of the upload."
    )
    kind: AttachmentKind = Field(..., description="How the file was processed.")
    url: str = Field(..., description="Public URL to view the saved raw file.")
    redacted_url: Optional[str] = Field(
        default=None,
        description="URL of a PII-redacted copy of the image (images only).",
    )
    extracted_text: Optional[str] = Field(
        default=None,
        description="Raw text extracted from this file (OCR for images).",
    )
    masked_text: Optional[str] = Field(
        default=None,
        description="PII-masked version of this file's extracted text.",
    )


class EmailAnalysis(BaseModel):
    """Structured email analysis returned by an LLM."""

    summary: str = Field(
        ..., description="A short (2-3 sentence) summary of the email."
    )
    sentiment: Sentiment = Field(
        ..., description="Overall sentiment of the email."
    )
    sentiment_reason: str = Field(
        ..., description="One-line justification for the sentiment."
    )


class AnalysisResult(BaseModel):
    """One email analysis, labelled by which model produced it and on what.

    Multiple of these are returned so the caller can compare providers
    (Ollama vs OpenAI) and inputs (masked vs unmasked).
    """

    label: str = Field(..., description="Human-readable label, e.g. 'Ollama · masked'.")
    provider: str = Field(..., description="LLM provider, e.g. 'ollama' or 'openai'.")
    model: str = Field(..., description="Model identifier used for this analysis.")
    masked: bool = Field(
        ..., description="Whether this analysis ran on masked (True) or raw text."
    )
    analysis: EmailAnalysis = Field(..., description="The analysis output.")


class AnalysisComparison(BaseModel):
    """A judge LLM's verdict on whether masking preserved the analytical context.

    The judge evaluates the central question of this project: did the analysis
    of the MASKED text capture the same essential context as the unmasked text,
    i.e. can we get the context *without* exposing personal information?
    """

    context_preserved: bool = Field(
        ...,
        description="True if the masked analysis retained the essential context "
        "(intent, issue, urgency), False if masking lost important meaning.",
    )
    best_label: str = Field(
        ...,
        description="Label of the analysis that best delivers full context "
        "WITHOUT exposing PII (matches an AnalysisResult.label).",
    )
    verdict: str = Field(
        ...,
        description="Short (2-3 sentence) explanation: did masking preserve the "
        "context, and which approach best gets the context without personal info.",
    )


class EmailAnalyzeResponse(BaseModel):
    """Response body for ``POST /analyze-email``.

    Returns one or more :class:`AnalysisResult` entries in ``analyses`` so the
    masked/unmasked and Ollama/OpenAI variants can be compared side by side,
    plus an optional judge ``comparison`` picking the best one.
    """

    processable: bool = Field(
        ..., description="Whether the email passed validation and was analyzed."
    )
    message: Optional[str] = Field(
        default=None,
        description="Human-readable explanation, populated when not processable.",
    )
    original_text: str = Field(..., description="The raw email body as submitted.")
    extracted_text: Optional[str] = Field(
        default=None,
        description="Combined raw text extracted from all attachments.",
    )
    masked_text: Optional[str] = Field(
        default=None,
        description="PII-masked combined text (None if rejected).",
    )
    attachments: list["Attachment"] = Field(
        default_factory=list,
        description="Per-file details: saved URL, raw and masked extracted text.",
    )
    analyses: list[AnalysisResult] = Field(
        default_factory=list,
        description="One entry per LLM call (masked/unmasked × Ollama/OpenAI).",
    )
    comparison: Optional[AnalysisComparison] = Field(
        default=None,
        description="Judge LLM's verdict on which analysis is best (if >= 2 ran).",
    )


class AnalyzeResponse(BaseModel):
    """Response body for ``POST /analyze``."""

    processable: bool = Field(
        ..., description="Whether the ticket passed validation and was analyzed."
    )
    message: Optional[str] = Field(
        default=None,
        description="Human-readable explanation, populated when not processable.",
    )
    original_text: str = Field(..., description="The raw ticket text as submitted.")
    extracted_text: Optional[str] = Field(
        default=None,
        description="Combined raw text extracted from all attachments "
        "(PDF text and image OCR).",
    )
    masked_text: Optional[str] = Field(
        default=None,
        description="PII-masked combined text that was sent to the LLM "
        "(None if rejected).",
    )
    attachments: list[Attachment] = Field(
        default_factory=list,
        description="Per-file details: saved URL, raw and masked extracted text.",
    )
    classification: Optional[Classification] = Field(
        default=None, description="Structured LLM classification (None if rejected)."
    )
