"""The single prompt template shared by local inference, Claude, auto-label and training data (ADR-0006).

Messages are built in a model-neutral shape: a user turn with an image part followed by a text part.
Model-specific chat formatting (image tokens and so on) is left to the mlx-vlm processor or the API client.
JSON repair lives next to the template, because it undoes the formatting habits the template fights.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROMPT_VERSION = "v1"

OCR_TEMPLATE = """You are a document OCR engine. Read the document image and extract its content as JSON.

Return ONLY one JSON object that follows this template exactly:
{schema}

Rules:
- Use exactly the keys in the template. Do not add, rename or drop keys.
- "text" fields hold the text as printed. "number" fields hold the value as printed (digits where possible).
- A list in the template means zero or more items with that shape, in reading order.
- If a value is not present in the document, use null.
- No markdown, no code fences, no explanation: the first character must be {{ and the last must be }}."""

SCHEMA_SUGGEST_TEMPLATE = """You are designing an extraction schema for a set of similar documents.
Look at the {count} document images and propose one JSON template that covers the fields they share.

Template conventions:
- Leaf values are type names: "text" or "number".
- Repeated groups (line items, menu entries) are a list holding one object template.
- Use short snake_case keys.

Return ONLY the JSON template, with no markdown and no explanation."""


def render_schema(schema: dict[str, Any]) -> str:
    """Canonical text of a schema template as it appears inside the prompt."""
    return json.dumps(schema, ensure_ascii=False, indent=2)


def render_prompt(schema: dict[str, Any]) -> str:
    """The OCR instruction text for this schema. Identical for training and inference."""
    return OCR_TEMPLATE.format(schema=render_schema(schema))


def template_hash() -> str:
    """Short hash of the template text, recorded with each run next to PROMPT_VERSION."""
    return hashlib.sha256(OCR_TEMPLATE.encode("utf-8")).hexdigest()[:16]


def build_messages(schema: dict[str, Any], image_path: str | Path) -> list[dict[str, Any]]:
    """Chat messages asking the model to OCR one image into the schema."""
    return [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": str(image_path)},
                {"type": "text", "text": render_prompt(schema)},
            ],
        }
    ]


def render_answer(fields: Any) -> str:
    """Canonical assistant answer text for a label (compact JSON, key order kept)."""
    return json.dumps(fields, ensure_ascii=False, separators=(",", ":"))


def build_training_example(schema: dict[str, Any], image_path: str | Path, fields: Any) -> dict[str, Any]:
    """One training record: the inference messages plus the gold answer as the assistant turn."""
    messages = build_messages(schema, image_path)
    messages.append({"role": "assistant", "content": [{"type": "text", "text": render_answer(fields)}]})
    return {"images": [str(image_path)], "messages": messages}


def build_schema_suggest_messages(image_paths: list[str | Path]) -> list[dict[str, Any]]:
    """Messages asking for a schema template that fits the sample images (FR-51)."""
    content: list[dict[str, Any]] = [{"type": "image", "image": str(p)} for p in image_paths]
    content.append({"type": "text", "text": SCHEMA_SUGGEST_TEMPLATE.format(count=len(image_paths))})
    return [{"role": "user", "content": content}]


@dataclass(frozen=True)
class ParsedOutput:
    """Result of reading model text as JSON. `fields` is None when no JSON object could be recovered."""

    fields: dict[str, Any] | None
    raw: str
    ok: bool
    repaired: bool
    error: str | None = None


_FENCE = re.compile(r"```[ \t]*(?:json|JSON)?[ \t]*\r?\n?(.*?)```", re.DOTALL)


def _load_object(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def parse_json_output(raw: str | None) -> ParsedOutput:
    """Parse model output (FR-22): plain JSON, else fenced JSON, else the outermost {...}; else invalid."""
    text = raw or ""
    direct = _load_object(text.strip())
    if direct is not None:
        return ParsedOutput(direct, text, ok=True, repaired=False)
    for match in _FENCE.finditer(text):
        fenced = _load_object(match.group(1).strip())
        if fenced is not None:
            return ParsedOutput(fenced, text, ok=True, repaired=True)
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        outer = _load_object(text[start : end + 1])
        if outer is not None:
            return ParsedOutput(outer, text, ok=True, repaired=True)
    return ParsedOutput(None, text, ok=False, repaired=False, error="Output is not a JSON object")
