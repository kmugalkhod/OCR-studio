"""Schema templates (FR-13): compile a JSON template into a validator and list its field paths.

A template is a JSON object whose leaves name a field type (`text`, `number`, `date`). A nested object
groups fields (`a.b`). A one-element list holding an object is a list field: every item is validated against
that object and its leaves are listed with type `list item` (path `menu[].name`). A label value of `null`
means "not present on the document" and is always valid; a missing key or an unexpected key is an error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

LEAF_TYPES = ("text", "number", "date")
LIST_ITEM = "list item"

DEFAULT_CORD_SCHEMA: dict[str, Any] = {
    "menu": [{"name": "text", "count": "number", "price": "number"}],
    "subtotal": "number",
    "tax": "number",
    "total": "number",
}

_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ \-]{0,63}$")
# Numbers on receipts come as text: "16,500", "Rp. 39.000", "1 x", "(2)". Allow a short non-digit
# prefix/suffix (currency, count markers) around one run of digits and separators.
_NUMBER_RE = re.compile(r"^\D{0,4}?[-+(]?\d[\d.,\s']*\)?\D{0,4}$")
# Dates are accepted loosely: digits with common separators, optionally with month names and a time.
_DATE_RE = re.compile(r"^(?=.*\d)[\w\s/.,:\-]{4,40}$")


class SchemaError(ValueError):
    """The template itself is invalid; `errors` lists every problem found."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class FieldSpec:
    """One leaf of a template: its dotted path, listed type and, for list items, the underlying leaf type."""

    path: str
    type: str
    item_type: str | None = None
    group: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """JSON-friendly form for API responses."""
        return {"path": self.path, "type": self.type, "item_type": self.item_type, "group": self.group}


def check_template(template: Any) -> list[str]:
    """Return every problem with a template (empty when it is valid). Used by the schema editor."""
    errors: list[str] = []
    if not isinstance(template, dict):
        return ["The schema must be a JSON object of fields"]
    if not template:
        return ["The schema has no fields"]
    _check_object(template, "", errors, in_list=False)
    return errors


def _check_object(obj: dict, prefix: str, errors: list[str], in_list: bool) -> None:
    for key, value in obj.items():
        path = f"{prefix}{key}"
        if not isinstance(key, str) or not _KEY_RE.match(key):
            errors.append(f"'{path}': field names use letters, digits, '_', '-' or spaces (max 64 chars)")
            continue
        if isinstance(value, str):
            if value not in LEAF_TYPES:
                errors.append(f"'{path}': unknown type '{value}' (use one of {', '.join(LEAF_TYPES)})")
        elif isinstance(value, dict):
            if not value:
                errors.append(f"'{path}': an object needs at least one field")
            else:
                _check_object(value, f"{path}.", errors, in_list)
        elif isinstance(value, list):
            if in_list:
                errors.append(f"'{path}': lists inside list items are not supported")
            elif len(value) != 1 or not isinstance(value[0], dict) or not value[0]:
                errors.append(f"'{path}': a list field is a list with exactly one object describing an item")
            else:
                _check_object(value[0], f"{path}[].", errors, in_list=True)
        else:
            errors.append(f"'{path}': expected a type name, an object or a one-object list")


def field_paths(template: dict) -> list[FieldSpec]:
    """List the template's leaves in template order. The template must be valid."""
    out: list[FieldSpec] = []

    def walk(obj: dict, prefix: str, group: str | None) -> None:
        for key, value in obj.items():
            path = f"{prefix}{key}"
            if isinstance(value, str):
                if group is None:
                    out.append(FieldSpec(path, value))
                else:
                    out.append(FieldSpec(path, LIST_ITEM, item_type=value, group=group))
            elif isinstance(value, dict):
                walk(value, f"{path}.", group)
            else:
                walk(value[0], f"{path}[].", group or path)

    walk(template, "", None)
    return out


def _leaf_error(kind: str, value: Any) -> str | None:
    if value is None:
        return None
    if kind == "text":
        return None if isinstance(value, str) else f"expected text, got {_kind(value)}"
    if kind == "number":
        if isinstance(value, bool):
            return "expected a number, got a boolean"
        if isinstance(value, int | float):
            return None
        if isinstance(value, str) and _NUMBER_RE.match(value.strip()):
            return None
        return f"expected a number, got {_describe(value)}"
    if isinstance(value, str) and _DATE_RE.match(value.strip()):
        return None
    return f"expected a date, got {_describe(value)}"


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


def _describe(value: Any) -> str:
    return repr(value) if isinstance(value, str) else _kind(value)


@dataclass
class CompiledSchema:
    """A validated template plus a `validate(label)` method that returns error reasons."""

    template: dict[str, Any]
    fields: list[FieldSpec] = field(default_factory=list)

    def validate(self, label: Any) -> list[str]:
        """Return every reason the label does not match the schema (empty when it is valid)."""
        if not isinstance(label, dict):
            return [f"label must be a JSON object, got {_kind(label)}"]
        errors: list[str] = []
        self._validate_object(self.template, label, "", errors)
        return errors

    def _validate_object(self, spec: dict, value: dict, prefix: str, errors: list[str]) -> None:
        for key, sub in spec.items():
            path = f"{prefix}{key}"
            if key not in value:
                errors.append(f"missing field '{path}'")
                continue
            self._validate_value(sub, value[key], path, errors)
        for key in value:
            if key not in spec:
                errors.append(f"unexpected field '{prefix}{key}'")

    def _validate_value(self, spec: Any, value: Any, path: str, errors: list[str]) -> None:
        if value is None:
            return
        if isinstance(spec, str):
            problem = _leaf_error(spec, value)
            if problem:
                errors.append(f"'{path}': {problem}")
        elif isinstance(spec, dict):
            if not isinstance(value, dict):
                errors.append(f"'{path}': expected an object, got {_kind(value)}")
            else:
                self._validate_object(spec, value, f"{path}.", errors)
        else:
            if not isinstance(value, list):
                errors.append(f"'{path}': expected a list, got {_kind(value)}")
                return
            for i, item in enumerate(value):
                if not isinstance(item, dict):
                    errors.append(f"'{path}[{i}]': expected an object, got {_kind(item)}")
                else:
                    self._validate_object(spec[0], item, f"{path}[{i}].", errors)


def compile_schema(template: Any) -> CompiledSchema:
    """Compile a template into a validator; raises SchemaError listing every problem."""
    errors = check_template(template)
    if errors:
        raise SchemaError(errors)
    return CompiledSchema(template=template, fields=field_paths(template))


def infer_template(labels: list[Any]) -> dict[str, Any]:
    """Build a template from example labels (numbers become `number`, everything else `text`).

    Used when a zip with labels is imported without a schema. Falls back to the CORD schema when no label
    is an object.
    """
    template: dict[str, Any] = {}

    def merge(target: dict, obj: dict, in_list: bool) -> None:
        for key, value in obj.items():
            if not isinstance(key, str) or not _KEY_RE.match(key):
                continue
            if isinstance(value, dict) and value:
                sub = target.get(key)
                if not isinstance(sub, dict):
                    sub = target[key] = {}
                merge(sub, value, in_list)
            elif isinstance(value, list) and not in_list and any(isinstance(i, dict) and i for i in value):
                sub = target.get(key)
                if not isinstance(sub, list):
                    sub = target[key] = [{}]
                for item in value:
                    if isinstance(item, dict):
                        merge(sub[0], item, True)
            elif value is None:
                target.setdefault(key, None)  # type unknown until a non-null example shows up
            else:
                kind = "number" if _is_number(value) else "text"
                current = target.get(key)
                downgrade = current == "number" and kind == "text"
                if current is None or not isinstance(current, str) or downgrade:
                    target[key] = kind

    for label in labels:
        if isinstance(label, dict):
            merge(template, label, False)
    _prune(template)
    return template if template and not check_template(template) else dict(DEFAULT_CORD_SCHEMA)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _prune(obj: dict) -> None:
    for key in list(obj):
        value = obj[key]
        if value is None:
            obj[key] = "text"
        elif isinstance(value, dict):
            _prune(value)
            if not value:
                del obj[key]
        elif isinstance(value, list):
            _prune(value[0])
            if not value[0]:
                del obj[key]
