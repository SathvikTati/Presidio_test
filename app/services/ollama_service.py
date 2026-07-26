"""Communication with the local Ollama LLM.

Uses Ollama's HTTP chat API with ``format="json"`` and ``temperature=0`` so the
model reliably returns a single JSON object. The raw response is parsed and
validated against a Pydantic model, so any out-of-vocabulary or malformed
output from the model is rejected here rather than surfacing to the caller.
"""

from __future__ import annotations

import json
from typing import TypeVar

import requests
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.exceptions import OllamaError
from app.logging_config import get_logger
from app.models.schemas import AnalysisComparison, Classification, EmailAnalysis

logger = get_logger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)


class OllamaService:
    """Thin client around the Ollama chat endpoint."""

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._model = settings.ollama_model
        self._temperature = settings.ollama_temperature
        self._timeout = settings.ollama_timeout_seconds

    # --- provider interface (shared with OpenAIService) ---
    name = "ollama"
    display_name = "Ollama"
    hosted = False  # runs locally, so raw PII never leaves the machine

    @property
    def model(self) -> str:
        return self._model

    @property
    def enabled(self) -> bool:
        return True

    def classify(self, system_prompt: str, user_prompt: str) -> Classification:
        """Send prompts to Ollama and return a validated ticket classification."""
        return self._complete(system_prompt, user_prompt, Classification)

    def analyze_email(
        self, system_prompt: str, user_prompt: str
    ) -> EmailAnalysis:
        """Send prompts to Ollama and return a validated email analysis."""
        return self._complete(system_prompt, user_prompt, EmailAnalysis)

    def judge_analyses(
        self, system_prompt: str, user_prompt: str
    ) -> AnalysisComparison:
        """Compare several analyses and return a validated verdict."""
        return self._complete(system_prompt, user_prompt, AnalysisComparison)

    # --------------------------------------------------------------- internals

    def _complete(
        self, system_prompt: str, user_prompt: str, model_cls: type[ModelT]
    ) -> ModelT:
        """Run a JSON chat completion and validate it against ``model_cls``.

        Raises:
            OllamaError: If the backend is unreachable, times out, or returns
                content that cannot be parsed/validated.
        """
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "format": "json",
            "options": {"temperature": self._temperature},
        }

        content = self._post_chat(payload)
        data = self._parse_json(content)
        return self._validate(data, model_cls)

    def _post_chat(self, payload: dict) -> str:
        """POST to ``/api/chat`` and return the message content string."""
        url = f"{self._base_url}/api/chat"
        logger.info("Calling Ollama model '%s' at %s", self._model, url)
        try:
            response = requests.post(url, json=payload, timeout=self._timeout)
            response.raise_for_status()
        except requests.exceptions.ConnectionError as exc:
            raise OllamaError(
                f"Could not connect to Ollama at {self._base_url}. "
                "Is the Ollama server running?"
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise OllamaError(
                f"Ollama request timed out after {self._timeout}s."
            ) from exc
        except requests.exceptions.HTTPError as exc:
            detail = self._safe_error_detail(exc)
            raise OllamaError(f"Ollama returned an error: {detail}") from exc

        try:
            body = response.json()
            return body["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise OllamaError(
                "Ollama response was not in the expected format."
            ) from exc

    @staticmethod
    def _safe_error_detail(exc: requests.exceptions.HTTPError) -> str:
        """Extract a human-readable error, hinting at a missing model."""
        response = exc.response
        text = ""
        if response is not None:
            try:
                text = response.json().get("error", response.text)
            except ValueError:
                text = response.text
        if "not found" in text.lower() or "no such model" in text.lower():
            return (
                f"{text.strip()} - the model may not be pulled. "
                "Run: ollama pull <model>."
            )
        return text.strip() or "unknown error"

    @staticmethod
    def _parse_json(content: str) -> dict:
        """Parse the model's JSON content, tolerating minor stray wrapping."""
        content = (content or "").strip()
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Best-effort recovery: grab the outermost {...} block.
            start = content.find("{")
            end = content.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(content[start : end + 1])
                except json.JSONDecodeError:
                    pass
            logger.error("Unparseable LLM output: %r", content)
            raise OllamaError("The LLM did not return valid JSON.")

    @staticmethod
    def _validate(data: dict, model_cls: type[ModelT]) -> ModelT:
        """Validate the parsed dict against ``model_cls``."""
        try:
            return model_cls.model_validate(data)
        except ValidationError as exc:
            logger.error(
                "LLM JSON failed %s validation: %s", model_cls.__name__, exc
            )
            raise OllamaError(
                "The LLM returned JSON that did not match the required "
                f"{model_cls.__name__} schema."
            ) from exc
