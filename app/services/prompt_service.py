"""Prompt construction for ticket classification and email analysis.

Prompt **text** is data, not code: the templates live in an editable JSON file
(``prompts.json`` by default) so wording can be changed without touching Python.
The templates contain ``{tokens}`` (e.g. ``{categories}``, ``{ticket}``,
``{placeholder_guidance}``) that this service fills in at request time.

The allowed values for tickets are still derived from the enums in
:mod:`app.models.schemas`, so the ``{categories}``/``{priorities}``/etc. tokens
can never drift from what the API will accept - only the surrounding wording is
editable.

If the JSON file is missing or invalid, built-in defaults (mirrored here) are
used so the service always starts. Individual missing keys fall back to their
default too.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from app.config import Settings
from app.logging_config import get_logger
from app.models.schemas import Category, Priority, Sentiment, Team

logger = get_logger(__name__)

# Built-in defaults, used as a fallback and merged under any JSON overrides.
_DEFAULT_PROMPTS: dict = {
    "placeholder_guidance": (
        "IMPORTANT — reading masked text:\n"
        "The text has had personal data replaced with placeholder tokens such "
        "as <PERSON>, <EMAIL>, <PHONE>, <LOCATION>, <CREDIT_CARD> and "
        "<IP_ADDRESS>. Each placeholder stands for a real entity of that type. "
        "Do NOT treat a placeholder as missing information, an error, or a "
        "redaction to comment on. Instead, read the surrounding words to "
        "understand the actual meaning, intent and urgency. Focus on the "
        "CONTEXT around each placeholder (what is being asked, what went wrong, "
        "who is affected, how urgent it is), not on the hidden value itself. "
        "The placeholders should not reduce your understanding of the message."
    ),
    "ticket": {
        "system": (
            "You are an enterprise support-ticket classification engine.\n"
            "First, understand the ticket's core context: what the user is "
            "trying to do, what is failing, who/what is affected, and how "
            "urgent it is. Then classify it based on that understanding.\n\n"
            "Respond with ONLY a single valid JSON object. Do not include "
            "markdown, code fences, comments, or any text before or after the "
            "JSON.\n\n"
            "The JSON object MUST have exactly these keys:\n"
            '  "category"      - one of: {categories}\n'
            '  "sentiment"     - one of: {sentiments}\n'
            '  "priority"      - one of: {priorities}\n'
            '  "assigned_team" - one of: {teams}\n'
            '  "reason"        - a short (one sentence) justification that '
            "references the concrete issue in the ticket\n\n"
            "Priority rules (judge by real-world impact, inferred from context):\n"
            "  - Critical: production outages or security breaches.\n"
            "  - High: login or payment failures.\n"
            "  - Medium: bugs and performance issues.\n"
            "  - Low: general requests or feature requests.\n\n"
            "Choose the single best-fitting value for each field. If nothing "
            'fits the category, use "Other".\n\n{placeholder_guidance}'
        ),
        "user": (
            "Read the following support ticket, focusing on its context and "
            "intent, then classify it and return only the JSON object:\n\n"
            "---TICKET START---\n{ticket}\n---TICKET END---"
        ),
    },
    "email": {
        "system": (
            "You are an email analysis assistant.\n"
            "Your goal is to understand the email in context: identify the "
            "sender's main intent, the key request or issue, any deadlines or "
            "urgency, and the overall tone. Prioritise capturing this context "
            "accurately over restating surface details.\n\n"
            "Respond with ONLY a single valid JSON object. Do not include "
            "markdown, code fences, comments, or any text before or after the "
            "JSON.\n\n"
            "The JSON object MUST have exactly these keys:\n"
            '  "summary"          - a concise 2-3 sentence summary that '
            "captures WHO wants WHAT, WHY, and any urgency or deadline\n"
            '  "sentiment"        - one of: {sentiments}\n'
            '  "sentiment_reason" - a one-line justification, citing the words '
            "or situation that drive the sentiment\n\n{placeholder_guidance}"
        ),
        "user": (
            "Read the following email, focusing on its context, intent and "
            "urgency, then return only the JSON object:\n\n"
            "---EMAIL START---\n{email}\n---EMAIL END---"
        ),
    },
    "email_judge": {
        "system": (
            "You are evaluating whether PII masking preserved the analytical "
            "context of an email.\n"
            "You are given several analyses of the SAME email. Some ran on "
            "MASKED text (personal data replaced by placeholders like <PERSON>, "
            "<EMAIL>, <PHONE>) and some on the raw UNMASKED text. Each analysis "
            "has a label, a summary, and a sentiment.\n\n"
            "The goal of this system is to obtain accurate context — the "
            "sender's intent, the key request or issue, and any urgency — "
            "WITHOUT exposing personal information. Masking is a SUCCESS when "
            "the masked analysis conveys the SAME essential context as the "
            "unmasked one.\n\n"
            "Evaluate:\n"
            "1. Did the MASKED analysis capture the same essential context "
            "(intent, issue, urgency, request) as the UNMASKED analysis? Losing "
            "only the literal identity (a name becoming <PERSON>) is NOT context "
            "loss; losing the meaning, the problem, or the urgency IS.\n"
            "2. Which analysis best achieves the goal of full context WITHOUT "
            "exposing PII? Prefer a MASKED analysis when it preserves the "
            "context, because it achieves the goal privately. Only prefer an "
            "unmasked analysis if masking GENUINELY lost essential context. Do "
            "NOT reward an analysis merely for showing real names or identifiers "
            "— that is a privacy cost, not a quality gain.\n\n"
            "Respond with ONLY a single valid JSON object with exactly these "
            "keys:\n"
            '  "context_preserved" - true if the masked analysis retained the '
            "essential context, false if masking lost important meaning\n"
            '  "best_label" - the label of the analysis that best delivers '
            "context without exposing PII, copied EXACTLY from the labels "
            "provided\n"
            '  "verdict" - 2-3 sentences: did masking preserve the context, and '
            "which approach best gets the context without personal info"
        ),
        "user": (
            "Compare the following analyses of the same email and return only "
            "the JSON object. Valid values for best_label are exactly: "
            "{valid_labels}.\n\n"
            "---ANALYSES START---\n{analyses}\n---ANALYSES END---"
        ),
    },
}


class PromptService:
    """Builds the system and user prompts sent to the LLM, from editable JSON."""

    def __init__(self, settings: Settings) -> None:
        self._prompts = self._load(settings.prompts_file)

    def _join(self, values: list[str]) -> str:
        return ", ".join(values)

    # --------------------------------------------------------------- rendering

    @staticmethod
    def _render(template: str, **values: str) -> str:
        """Substitute ``{token}`` placeholders without touching other braces."""
        out = template
        for key, value in values.items():
            out = out.replace("{" + key + "}", value)
        return out

    def _tmpl(self, group: str, name: str) -> str:
        """Return one template string (falls back to default if absent)."""
        section = self._prompts.get(group) or {}
        if name in section:
            return section[name]
        logger.warning(
            "Prompt '%s.%s' missing from config; using built-in default.",
            group,
            name,
        )
        return _DEFAULT_PROMPTS[group][name]

    @property
    def _guidance(self) -> str:
        return self._prompts.get("placeholder_guidance") or _DEFAULT_PROMPTS[
            "placeholder_guidance"
        ]

    # ----------------------------------------------------------------- ticket

    def build_system_prompt(self) -> str:
        """Return the system prompt for ticket classification."""
        return self._render(
            self._tmpl("ticket", "system"),
            categories=self._join([c.value for c in Category]),
            sentiments=self._join([s.value for s in Sentiment]),
            priorities=self._join([p.value for p in Priority]),
            teams=self._join([t.value for t in Team]),
            placeholder_guidance=self._guidance,
        )

    def build_user_prompt(self, masked_ticket: str) -> str:
        """Return the user prompt containing the masked ticket."""
        return self._render(self._tmpl("ticket", "user"), ticket=masked_ticket)

    # ----------------------------------------------------------------- email

    def build_email_system_prompt(self) -> str:
        """Return the system prompt for email summary + sentiment analysis."""
        return self._render(
            self._tmpl("email", "system"),
            sentiments=self._join([s.value for s in Sentiment]),
            placeholder_guidance=self._guidance,
        )

    def build_email_user_prompt(self, email_text: str) -> str:
        """Return the user prompt containing the email body to analyse."""
        return self._render(self._tmpl("email", "user"), email=email_text)

    # ------------------------------------------------------------- judge/compare

    def build_email_judge_system_prompt(self) -> str:
        """Return the system prompt for comparing multiple email analyses."""
        return self._tmpl("email_judge", "system")

    def build_email_judge_user_prompt(self, analyses: list) -> str:
        """Return the user prompt listing the analyses to compare.

        Args:
            analyses: a list of objects with ``.label`` and ``.analysis``
                (which has ``.summary`` and ``.sentiment``).
        """
        blocks = []
        for item in analyses:
            a = item.analysis
            sentiment = getattr(a.sentiment, "value", a.sentiment)
            blocks.append(
                f"Label: {item.label}\n"
                f"Sentiment: {sentiment}\n"
                f"Summary: {a.summary}"
            )
        return self._render(
            self._tmpl("email_judge", "user"),
            valid_labels=", ".join(f'"{item.label}"' for item in analyses),
            analyses="\n\n---\n\n".join(blocks),
        )

    # ------------------------------------------------------------------ config

    def _load(self, prompts_file: str) -> dict:
        """Load prompt templates from JSON, merged over built-in defaults."""
        path = Path(prompts_file)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path

        merged = copy.deepcopy(_DEFAULT_PROMPTS)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            logger.warning(
                "Prompts file not found at %s; using built-in defaults.", path
            )
            return merged
        except (json.JSONDecodeError, OSError) as exc:
            logger.error(
                "Could not read prompts file %s (%s); using defaults.",
                path,
                exc,
            )
            return merged

        for key, value in raw.items():
            if key.startswith("_"):
                continue  # skip comment/help keys
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(
                    {k: v for k, v in value.items() if not k.startswith("_")}
                )
            else:
                merged[key] = value

        logger.info("Loaded prompt templates from %s", path)
        return merged
