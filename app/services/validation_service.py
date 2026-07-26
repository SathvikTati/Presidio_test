"""Ticket-text validation.

Rejects tickets that carry no actionable information *before* any expensive AI
processing happens. Three checks, cheapest first:

1. Empty / whitespace-only text.
2. Text consisting solely of greetings / pleasantries.
3. Fewer than ``min_meaningful_words`` meaningful words.

A "meaningful" word is one that is neither a greeting nor a stop-word-like
filler, so "payment", "issue" or "help" on their own are correctly rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.config import Settings
from app.logging_config import get_logger

logger = get_logger(__name__)

# Words that never add actionable meaning to a support ticket.
_GREETINGS: frozenset[str] = frozenset(
    {
        "hi",
        "hii",
        "hey",
        "hello",
        "helo",
        "yo",
        "greetings",
        "thanks",
        "thank",
        "thankyou",
        "ty",
        "thx",
        "bye",
        "goodbye",
        "cya",
        "regards",
        "cheers",
        "please",
        "pls",
        "plz",
        "ok",
        "okay",
        "hola",
        "sup",
        "morning",
        "afternoon",
        "evening",
        "welcome",
    }
)

# Common English filler words that carry no ticket-specific signal.
_FILLER: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "am",
        "are",
        "was",
        "were",
        "be",
        "been",
        "i",
        "me",
        "my",
        "we",
        "you",
        "your",
        "it",
        "this",
        "that",
        "to",
        "of",
        "and",
        "or",
        "but",
        "for",
        "with",
        "in",
        "on",
        "at",
        "so",
        "just",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "can",
        "will",
        "would",
        "there",
        "here",
        "some",
        "any",
    }
)

_WORD_RE = re.compile(r"[A-Za-z0-9']+")


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of validating ticket text."""

    is_valid: bool
    reason: str | None = None


class ValidationService:
    """Validates that a ticket contains enough actionable information."""

    def __init__(self, settings: Settings) -> None:
        self._min_meaningful_words = settings.min_meaningful_words

    def validate(self, text: str) -> ValidationResult:
        """Validate ``text`` and return a :class:`ValidationResult`."""
        stripped = (text or "").strip()

        if not stripped:
            logger.info("Rejected input: empty text.")
            return ValidationResult(
                is_valid=False,
                reason="The text is empty. Please describe your issue in detail.",
            )

        words = [w.lower() for w in _WORD_RE.findall(stripped)]

        if words and all(word in _GREETINGS for word in words):
            logger.info("Rejected input: greeting-only content.")
            return ValidationResult(
                is_valid=False,
                reason=(
                    "The text appears to contain only a greeting. "
                    "Please describe your issue in detail."
                ),
            )

        meaningful = [
            w for w in words if w not in _GREETINGS and w not in _FILLER
        ]

        if len(meaningful) < self._min_meaningful_words:
            logger.info(
                "Rejected input: %d meaningful word(s), need >= %d.",
                len(meaningful),
                self._min_meaningful_words,
            )
            return ValidationResult(
                is_valid=False,
                reason=(
                    "The text does not contain enough information to be "
                    f"processed. Please provide at least "
                    f"{self._min_meaningful_words} meaningful words describing "
                    "your issue."
                ),
            )

        return ValidationResult(is_valid=True)
