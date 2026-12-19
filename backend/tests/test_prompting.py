from __future__ import annotations

import json

import pytest

from app.core import prompting
from app.core.prompting import (
    PROMPT_VERSION,
    build_messages,
    build_training_example,
    parse_json_output,
    render_prompt,
)

CORD_SCHEMA = {
    "menu": [{"nm": "text", "cnt": "number", "price": "number"}],
    "total": {"total_price": "text"},
}
FIELDS = {"menu": [{"nm": "Latte", "cnt": "1", "price": "4.50"}], "total": {"total_price": "4.50"}}


def test_train_and_infer_get_identical_prompt() -> None:
    infer_messages = build_messages(CORD_SCHEMA, "/data/a.png")
    example = build_training_example(CORD_SCHEMA, "/data/a.png", FIELDS)
    assert example["messages"][: len(infer_messages)] == infer_messages
    assert example["messages"][-1] == {
        "role": "assistant",
        "content": [{"type": "text", "text": json.dumps(FIELDS, separators=(",", ":"))}],
    }
    assert example["images"] == ["/data/a.png"]


def test_prompt_embeds_schema_and_is_stable() -> None:
    prompt = render_prompt(CORD_SCHEMA)
    assert prompt == render_prompt(json.loads(json.dumps(CORD_SCHEMA)))
    assert '"total_price": "text"' in prompt
    assert "ONLY one JSON object" in prompt
    assert render_prompt({"a": "text"}) != prompt


def test_prompt_version_and_hash() -> None:
    assert PROMPT_VERSION
    assert len(prompting.template_hash()) == 16


def test_message_shape_is_image_then_text() -> None:
    (message,) = build_messages(CORD_SCHEMA, "x.png")
    assert message["role"] == "user"
    assert [p["type"] for p in message["content"]] == ["image", "text"]


def test_plain_json_parses_without_repair() -> None:
    out = parse_json_output(json.dumps(FIELDS))
    assert out.ok and not out.repaired and out.fields == FIELDS


@pytest.mark.parametrize(
    "raw",
    [
        f"```json\n{json.dumps(FIELDS)}\n```",
        f"```\n{json.dumps(FIELDS)}\n```",
        f"Here is the result:\n```json\n{json.dumps(FIELDS, indent=2)}\n```\nLet me know!",
    ],
)
def test_fenced_json_is_repaired(raw: str) -> None:
    out = parse_json_output(raw)
    assert out.ok and out.repaired and out.fields == FIELDS
    assert out.raw == raw


def test_prose_plus_json_is_repaired() -> None:
    out = parse_json_output(f"Sure! The receipt says {json.dumps(FIELDS)} and that is all.")
    assert out.ok and out.repaired and out.fields == FIELDS


@pytest.mark.parametrize("raw", ["", None, "no json here", "{not: valid", '{"a": 1', "[1, 2]", "}{"])
def test_garbage_is_invalid(raw: str | None) -> None:
    out = parse_json_output(raw)
    assert not out.ok
    assert out.fields is None
    assert out.raw == (raw or "")
    assert out.error
