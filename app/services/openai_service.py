"""Communication with OpenAI (optional second LLM provider).

Used by the email flow to run the *same* analysis on OpenAI so its output can be
compared against the local Ollama model. This provider is optional: if no API
key is configured it is simply not used.

Because OpenAI is a **hosted** API, the orchestrator only ever sends it MASKED
text by default (see ``EmailService`` and ``Settings.openai_allow_unmasked``).
"""

from __future__ import annotations

import json
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.exceptions import OpenAIError
from app.logging_config import get_logger
from app.models.schemas import AnalysisComparison, Classification, EmailAnalysis

logger = get_logger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


class OpenAIService:
    """Thin client around the OpenAI Chat Completions API."""

    def __init__(self, settings: Settings) -> None:
        self._model = settings.openai_model
        self._temperature = settings.openai_temperature
        self._timeout = settings.openai_timeout_seconds
        self._enabled = settings.openai_enabled
        self._client = None

        if self._enabled:
            try:
                from openai import OpenAI

                kwargs: dict = {
                    "api_key": settings.openai_api_key,
                    "timeout": self._timeout,
                }
                if settings.openai_base_url.strip():
                    kwargs["base_url"] = settings.openai_base_url.strip()
                self._client = OpenAI(**kwargs)
                logger.info("OpenAI provider enabled (model=%s).", self._model)
            except ImportError:
                logger.error(
                    "openai package not installed; OpenAI provider disabled."
                )
                self._enabled = False

    # --- provider interface (shared with OllamaService) ---
    name = "openai"
    display_name = "OpenAI"
    hosted = True  # hosted API: only send it masked text unless opted in

    @property
    def enabled(self) -> bool:
        """Whether OpenAI is configured and ready to use."""
        return self._enabled and self._client is not None

    @property
    def model(self) -> str:
        return self._model

    def classify(self, system_prompt: str, user_prompt: str) -> Classification:
        """Classify a ticket with OpenAI and return a validated result."""
        return self._complete(system_prompt, user_prompt, Classification)

    def analyze_email(
        self, system_prompt: str, user_prompt: str
    ) -> EmailAnalysis:
        """Analyse an email with OpenAI and return a validated result."""
        return self._complete(system_prompt, user_prompt, EmailAnalysis)

    def judge_analyses(
        self, system_prompt: str, user_prompt: str
    ) -> AnalysisComparison:
        """Compare several analyses with OpenAI and return a validated verdict."""
        return self._complete(system_prompt, user_prompt, AnalysisComparison)

    # --------------------------------------------------------------- internals

    def _complete(
        self, system_prompt: str, user_prompt: str, model_cls: type[ModelT]
    ) -> ModelT:
        """Run a JSON chat completion and validate it against ``model_cls``."""
        if not self.enabled:
            raise OpenAIError("OpenAI provider is not configured.")

        logger.info("Calling OpenAI model '%s'.", self._model)
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                temperature=self._temperature,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except Exception as exc:  # openai raises many subclasses
            logger.exception("OpenAI request failed.")
            raise OpenAIError(f"OpenAI request failed: {exc}") from exc

        content = (response.choices[0].message.content or "").strip()
        data = self._parse_json(content)
        return self._validate(data, model_cls)

    @staticmethod
    def _parse_json(content: str) -> dict:
        """Parse the model's JSON content, tolerating minor stray wrapping."""
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            start = content.find("{")
            end = content.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(content[start : end + 1])
                except json.JSONDecodeError:
                    pass
            logger.error("Unparseable OpenAI output: %r", content)
            raise OpenAIError("OpenAI did not return valid JSON.")

    @staticmethod
    def _validate(data: dict, model_cls: type[ModelT]) -> ModelT:
        """Validate the parsed dict against ``model_cls``."""
        try:
            return model_cls.model_validate(data)
        except ValidationError as exc:
            logger.error(
                "OpenAI JSON failed %s validation: %s", model_cls.__name__, exc
            )
            raise OpenAIError(
                "OpenAI returned JSON that did not match the required "
                f"{model_cls.__name__} schema."
            ) from exc
