"""PII detection and masking using Microsoft Presidio.

This is the security-critical service: it guarantees that no PII ever reaches
the LLM. It detects entities (person names, emails, phone numbers, IP
addresses, locations, credit-card numbers, and more) and replaces each with a
readable placeholder token such as ``<PERSON>`` or ``<EMAIL>``.

**What gets masked is data, not code.** The entity list, their placeholder
tokens, the score threshold, and any custom regex recognizers all live in an
editable JSON file (``pii_patterns.json`` by default). Edit that file to add or
remove masks without touching this module. If the file is missing or invalid a
safe built-in default is used so the service always starts.

The Presidio engines are relatively heavy to construct (they load a spaCy NLP
model), so a single instance is built once and reused for every request.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image
from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

from app.config import Settings
from app.logging_config import get_logger

logger = get_logger(__name__)

# Fallback used only if the JSON config cannot be loaded, so the service never
# fails to start.
_DEFAULT_ENTITIES: dict[str, str] = {
    "PERSON": "<PERSON>",
    "EMAIL_ADDRESS": "<EMAIL>",
    "PHONE_NUMBER": "<PHONE>",
    "IP_ADDRESS": "<IP_ADDRESS>",
    "LOCATION": "<LOCATION>",
    "CREDIT_CARD": "<CREDIT_CARD>",
    "US_SSN": "<SSN>",
    "IBAN_CODE": "<IBAN>",
    "URL": "<URL>",
    "DATE_TIME": "<DATE_TIME>",
}


class PIIMaskingService:
    """Masks PII in free text before it is handed to the LLM.

    Configuration (entities, placeholders, custom recognizers, threshold) is
    loaded from the JSON file referenced by ``settings.pii_patterns_file``.
    """

    def __init__(self, settings: Settings) -> None:
        self._language = settings.presidio_language
        config = self._load_config(settings.pii_patterns_file)

        self._placeholders: dict[str, str] = config["entities"]
        self._entities: list[str] = list(self._placeholders.keys())
        self._score_threshold: float = config["score_threshold"]
        # A config-level language overrides the settings default when present.
        self._language = config.get("language") or self._language

        logger.info("Initialising Presidio analyzer/anonymizer engines...")
        self._analyzer = AnalyzerEngine()
        self._register_custom_recognizers(config["custom_recognizers"])
        self._anonymizer = AnonymizerEngine()
        # Image redactor is built lazily on first use (it pulls in OpenCV and
        # builds a matplotlib font cache) so startup stays fast.
        self._image_redactor = None

        # Pre-build one OperatorConfig per entity so anonymisation is a lookup.
        self._operators = {
            entity: OperatorConfig("replace", {"new_value": placeholder})
            for entity, placeholder in self._placeholders.items()
        }
        self._operators["DEFAULT"] = OperatorConfig(
            "replace", {"new_value": "<REDACTED>"}
        )
        logger.info(
            "Presidio ready: %d entit(y/ies), threshold=%.2f -> %s",
            len(self._entities),
            self._score_threshold,
            self._entities,
        )

    def mask(self, text: str) -> str:
        """Return ``text`` with every detected PII entity replaced.

        Args:
            text: The raw text to sanitise.

        Returns:
            The masked text, safe to send to the LLM.
        """
        if not text or not text.strip():
            return text

        analyzer_results = self._analyzer.analyze(
            text=text,
            language=self._language,
            entities=self._entities,
            score_threshold=self._score_threshold,
        )

        logger.info(
            "Presidio detected %d PII entit(y/ies): %s",
            len(analyzer_results),
            sorted({r.entity_type for r in analyzer_results}),
        )

        anonymized = self._anonymizer.anonymize(
            text=text,
            analyzer_results=analyzer_results,
            operators=self._operators,
        )
        return anonymized.text

    def redact_image(self, image_bytes: bytes) -> bytes | None:
        """Return a PNG of ``image_bytes`` with detected PII boxed out.

        Uses ``presidio-image-redactor`` wrapping *this* service's configured
        analyzer, so the same entities, custom recognizers and threshold from
        ``pii_patterns.json`` apply to the image. Text inside the image is
        located via OCR and each PII region is filled with a solid box.

        Returns:
            Redacted PNG bytes, or ``None`` if redaction could not be performed
            (so callers can fall back gracefully).
        """
        try:
            redactor = self._get_image_redactor()
        except Exception:  # noqa: BLE001 - optional dependency / OCR engine
            logger.exception("Image redactor unavailable; skipping redaction.")
            return None

        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                rgb = img.convert("RGB")
                redacted = redactor.redact(
                    rgb,
                    fill=(0, 0, 0),
                    entities=self._entities,
                    score_threshold=self._score_threshold,
                )
            buffer = io.BytesIO()
            redacted.save(buffer, format="PNG")
            logger.info("Produced redacted image (%d bytes).", buffer.tell())
            return buffer.getvalue()
        except Exception:  # noqa: BLE001 - never fail the request over a preview
            logger.exception("Failed to redact image; returning None.")
            return None

    def _get_image_redactor(self):
        """Build (once) and return the Presidio image redactor engine."""
        if self._image_redactor is None:
            from presidio_image_redactor import (
                ImageAnalyzerEngine,
                ImageRedactorEngine,
            )

            logger.info("Building Presidio image redactor engine...")
            self._image_redactor = ImageRedactorEngine(
                image_analyzer_engine=ImageAnalyzerEngine(
                    analyzer_engine=self._analyzer
                )
            )
        return self._image_redactor

    # ------------------------------------------------------------------ config

    def _load_config(self, patterns_file: str) -> dict:
        """Load and normalise the masking config from JSON.

        Falls back to :data:`_DEFAULT_ENTITIES` on any error so the service
        always starts.
        """
        path = Path(patterns_file)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            logger.warning(
                "PII patterns file not found at %s; using built-in defaults.",
                path,
            )
            return self._default_config()
        except (json.JSONDecodeError, OSError) as exc:
            logger.error(
                "Could not read PII patterns file %s (%s); using defaults.",
                path,
                exc,
            )
            return self._default_config()

        entities = {
            k: v
            for k, v in (raw.get("entities") or {}).items()
            if not k.startswith("_")
        }
        if not entities:
            logger.warning(
                "PII patterns file %s has no 'entities'; using defaults.", path
            )
            return self._default_config()

        logger.info("Loaded PII masking config from %s", path)
        return {
            "entities": entities,
            "score_threshold": float(raw.get("score_threshold", 0.3)),
            "language": raw.get("language"),
            "custom_recognizers": [
                r
                for r in (raw.get("custom_recognizers") or [])
                if isinstance(r, dict) and r.get("entity")
            ],
        }

    @staticmethod
    def _default_config() -> dict:
        return {
            "entities": dict(_DEFAULT_ENTITIES),
            "score_threshold": 0.0,
            "language": None,
            "custom_recognizers": [],
        }

    def _register_custom_recognizers(self, recognizers: list[dict]) -> None:
        """Add JSON-defined regex recognizers to the analyzer registry."""
        for spec in recognizers:
            entity = spec["entity"]
            patterns = [
                Pattern(
                    name=p.get("name", f"{entity}-pattern"),
                    regex=p["regex"],
                    score=float(p.get("score", 0.6)),
                )
                for p in spec.get("patterns", [])
                if p.get("regex")
            ]
            if not patterns:
                continue
            recognizer = PatternRecognizer(
                supported_entity=entity,
                patterns=patterns,
                context=spec.get("context") or None,
                supported_language=self._language,
            )
            self._analyzer.registry.add_recognizer(recognizer)
            logger.info(
                "Registered custom recognizer for %s (%d pattern(s)).",
                entity,
                len(patterns),
            )
