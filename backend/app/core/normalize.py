"""Value normalisation and document flattening for matching (FR-30, FR-31).

normalize_value: lowercase, trim, collapse whitespace, strip currency symbols ($ € £ ¥ ₹ Rp) and thousands
separators, and render anything that parses as a number canonically, so "1,000.00", "Rp 1,000" and 1000 all
become "1000". Dot thousands ("60.000", "Rp 1.000.000") are read as thousands too. None and empty strings
mean "no value".

flatten: a document becomes a multiset of (field path without list indexes, normalised value), so list order
does not matter and duplicates count.
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any

CURRENCY_SYMBOLS = "$€£¥₹"
_CURRENCY_CHARS = re.compile(f"[{re.escape(CURRENCY_SYMBOLS)}]")
_RUPIAH = re.compile(r"(?:^rp\.?\s*(?=[\d+-]))|(?:(?<=\d)\s*rp\.?$)")
_WHITESPACE = re.compile(r"\s+")
_BARE_CURRENCY = frozenset({"rp", "rp."})  # a currency with no amount is no value
# 1,234,567.89 | 1 234 567.89 | 1234567.89 | .5 ; optional sign
_COMMA_THOUSANDS = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_SPACE_THOUSANDS = re.compile(r"^[+-]?\d{1,3}(?: \d{3})+(?:\.\d+)?$")
# 60.000 | 1.234.567: dot thousands, as printed on Indonesian (CORD) receipts. A single dot followed by
# exactly three digits is read as thousands, not a decimal; "0.500" (leading zero) and "12.50" stay decimals.
_DOT_THOUSANDS = re.compile(r"^[+-]?[1-9]\d{0,2}(?:\.\d{3})+$")
_PLAIN_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")


def _canonical_number(value: Decimal) -> str:
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def parse_number(text: str) -> Decimal | None:
    """Parse an already lowercased, trimmed, currency-free string as a number, else None."""
    if _COMMA_THOUSANDS.match(text):
        candidate = text.replace(",", "")
    elif _SPACE_THOUSANDS.match(text):
        candidate = text.replace(" ", "")
    elif _DOT_THOUSANDS.match(text):
        candidate = text.replace(".", "")
    elif _PLAIN_NUMBER.match(text):
        candidate = text
    else:
        return None
    try:
        return Decimal(candidate)
    except InvalidOperation:
        return None


def normalize_value(value: Any) -> str | None:
    """Normalised comparison key for a leaf value, or None for "no value"."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        try:
            return _canonical_number(Decimal(str(value)))
        except InvalidOperation:  # nan / inf
            return str(value).lower()
    text = _WHITESPACE.sub(" ", str(value)).strip().lower()
    text = _CURRENCY_CHARS.sub("", text).strip()
    text = _RUPIAH.sub("", text).strip()
    if not text or text in _BARE_CURRENCY:
        return None
    number = parse_number(text)
    return _canonical_number(number) if number is not None else text


def flatten(document: Any, prefix: str = "") -> Counter[tuple[str, str]]:
    """Multiset of (path without indexes, normalised value) pairs; no-value leaves are skipped."""
    pairs: Counter[tuple[str, str]] = Counter()
    if isinstance(document, dict):
        for key, value in document.items():
            pairs.update(flatten(value, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(document, list):
        for item in document:
            pairs.update(flatten(item, prefix))
    elif prefix:
        normalised = normalize_value(document)
        if normalised is not None:
            pairs[(prefix, normalised)] += 1
    return pairs


def schema_field_types(schema: Any, prefix: str = "", in_list: bool = False) -> dict[str, str]:
    """Map each leaf path of a schema template to its type; leaves inside a list are typed `list item`."""
    types: dict[str, str] = {}
    if isinstance(schema, dict):
        for key, value in schema.items():
            types.update(schema_field_types(value, f"{prefix}.{key}" if prefix else str(key), in_list))
    elif isinstance(schema, list):
        for item in schema[:1]:
            types.update(schema_field_types(item, prefix, True))
    elif prefix:
        types[prefix] = "list item" if in_list else str(schema)
    return types
