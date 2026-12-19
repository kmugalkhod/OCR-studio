"""QA edge cases for JSON repair (T-11)."""

import pytest

from app.core.prompting import parse_json_output


@pytest.mark.parametrize("raw", ["", "   ", "[1, 2]", "null", '{"a": 1'])
def test_non_object_or_truncated_is_invalid(raw: str) -> None:
    out = parse_json_output(raw)
    assert not out.ok and out.fields is None and out.error


def test_nested_fenced_object_is_repaired() -> None:
    out = parse_json_output('```\n{"a": {"b": 1}}\n```')
    assert out.ok and out.repaired and out.fields == {"a": {"b": 1}}


def test_brace_inside_string_in_prose() -> None:
    out = parse_json_output('Sure! {"a": "x}y"} hope it helps')
    assert out.ok and out.fields == {"a": "x}y"}
