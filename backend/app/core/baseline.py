"""Claude baseline through an OpenAI-compatible endpoint (LiteLLM), using the openai SDK.

Used for OCR, schema suggestion and auto-labelling. Retries with exponential backoff on 429, 5xx and transient
connection errors. The API key is never logged, returned, or included in repr() or error messages.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
import random
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import openai

from app.core.config import PricesConfig, Settings, get_settings, mock_mode
from app.core.infer import ModelUnavailableError, Prediction
from app.core.prompting import build_messages, build_schema_suggest_messages

log = logging.getLogger(__name__)


def claude_status(settings: Settings | None = None) -> tuple[bool, str | None]:
    """(available, reason). In mock mode Claude is always available."""
    settings = settings or get_settings()
    if mock_mode():
        return True, None
    missing = [
        name
        for name, value in (
            ("LLM_BASE_URL", settings.env.llm_base_url),
            ("LLM_API_KEY", settings.env.llm_api_key),
        )
        if not value
    ]
    if missing:
        return False, f"Claude baseline is disabled: set {' and '.join(missing)} in .env"
    if not settings.env.baseline_model:
        return False, (
            "Claude baseline is disabled: no model id. "
            "Set baseline.model in config.yaml or BASELINE_MODEL in .env"
        )
    return True, None


def cost_usd(prices: PricesConfig, tokens_in: int, tokens_out: int) -> float:
    """Claude cost for a call, from config prices per million tokens."""
    return (
        tokens_in * prices.claude_usd_per_m_input + tokens_out * prices.claude_usd_per_m_output
    ) / 1_000_000


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, openai.APIConnectionError):  # includes APITimeoutError
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


def _image_part(path: str) -> dict[str, Any]:
    mime = mimetypes.guess_type(path)[0] or "image/png"
    data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}


def to_openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert prompting's neutral messages to OpenAI chat format, inlining images as data URLs."""
    converted = []
    for message in messages:
        parts = []
        for part in message["content"]:
            if part["type"] == "image":
                parts.append(_image_part(part["image"]))
            else:
                parts.append({"type": "text", "text": part["text"]})
        converted.append({"role": message["role"], "content": parts})
    return converted


class ClaudeClient:
    """Claude over the configured proxy. Build it with get_claude_client()."""

    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self.model = settings.env.baseline_model
        self.max_retries = settings.autolabel.max_retries
        self.backoff_base_s = settings.autolabel.backoff_base_s
        self._sleep = sleep
        self._client = client or openai.OpenAI(
            base_url=settings.env.llm_base_url,
            api_key=settings.env.llm_api_key,
            max_retries=0,  # retries are ours, so backoff and logging are under our control
            timeout=120,
        )

    def __repr__(self) -> str:
        return f"ClaudeClient(model={self.model!r}, base_url={self.settings.env.llm_base_url!r})"

    def _chat(self, messages: list[dict[str, Any]], temperature: float) -> Prediction:
        payload = to_openai_messages(messages)
        attempt = 0
        while True:
            started = time.perf_counter()
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=payload,
                    temperature=temperature,
                    max_tokens=self.settings.inference.max_new_tokens,
                )
            except Exception as exc:
                if not _is_retryable(exc) or attempt >= self.max_retries:
                    raise
                delay = self.backoff_base_s * (2**attempt) * (1 + random.random() * 0.1)
                status = getattr(exc, "status_code", type(exc).__name__)
                log.warning(
                    "Claude call failed (%s), retry %d/%d in %.1fs",
                    status,
                    attempt + 1,
                    self.max_retries,
                    delay,
                )
                self._sleep(delay)
                attempt += 1
                continue
            latency = (time.perf_counter() - started) * 1000
            usage = getattr(response, "usage", None)
            return Prediction(
                text=response.choices[0].message.content or "",
                model="claude",
                latency_ms=latency,
                tokens_in=int(getattr(usage, "prompt_tokens", 0) or 0),
                tokens_out=int(getattr(usage, "completion_tokens", 0) or 0),
            )

    def ocr(self, image_path: Path, schema: dict[str, Any], *, temperature: float = 0.0) -> Prediction:
        """OCR one image into the schema with the shared prompt template."""
        return self._chat(build_messages(schema, image_path), temperature)

    def label(self, image_path: Path, schema: dict[str, Any], *, temperature: float = 0.0) -> Prediction:
        """Auto-label one image (same prompt as OCR; the double pass varies only the temperature)."""
        return self.ocr(image_path, schema, temperature=temperature)

    def suggest_schema(self, image_paths: list[Path]) -> Prediction:
        """Ask for a schema template that fits the sample images. Parse `text` with parse_json_output."""
        return self._chat(build_schema_suggest_messages(list(image_paths)), 0.0)


def get_claude_client(settings: Settings | None = None) -> Any:
    """MockClaude under MOCK_MODELS=1, else a ClaudeClient. Raises ModelUnavailableError if not configured."""
    settings = settings or get_settings()
    if mock_mode():
        from app.core.mocks import MockClaude  # noqa: PLC0415 - mock code loads only in mock mode

        return MockClaude(settings)
    available, reason = claude_status(settings)
    if not available:
        raise ModelUnavailableError(reason or "Claude baseline is not configured")
    return ClaudeClient(settings)
