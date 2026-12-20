from __future__ import annotations

from collections import Counter

import pytest

from app.core.normalize import flatten, normalize_value, schema_field_types


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Hello   World ", "hello world"),
        ("Le\tPetit\nCafé", "le petit café"),
        ("1,000.00", "1000"),
        (1000, "1000"),
        (1000.0, "1000"),
        ("$4.50", "4.5"),
        ("€ 9.90", "9.9"),
        ("£1,200", "1200"),
        ("¥ 60", "60"),
        ("₹1,260.00", "1260"),
        ("Rp 25,000", "25000"),
        ("Rp. 25,000", "25000"),
        ("25,000 Rp", "25000"),
        ("1 234 567.5", "1234567.5"),
        ("1.234.567", "1234567"),
        ("60.000", "60000"),  # dot thousands (CORD / IDR receipts)
        ("Rp 60.000", "60000"),
        ("Rp. 60.000", "60000"),
        ("60.000 Rp", "60000"),
        ("5.455", "5455"),
        ("1.000.000", "1000000"),
        ("-60.000", "-60000"),
        ("12.50", "12.5"),  # a genuine decimal stays a decimal
        ("0.500", "0.5"),  # a leading zero is never a thousands group
        ("1.5", "1.5"),
        ("60.0000", "60"),  # four digits after the dot: not thousands, a plain decimal
        ("-3.10", "-3.1"),
        ("0.00", "0"),
        (".5", "0.5"),
        ("2024-01-05", "2024-01-05"),
        ("05/01/2024", "05/01/2024"),
        ("RPM 3000", "rpm 3000"),  # 'rp' is only a currency when it touches a number
        (True, "true"),
    ],
)
def test_normalize_value(raw: object, expected: str) -> None:
    assert normalize_value(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "$", "Rp"])
def test_null_or_empty_is_no_value(raw: object) -> None:
    assert normalize_value(raw) is None


def test_numeric_equality_across_formats() -> None:
    assert normalize_value("1,000.00") == normalize_value(1000) == normalize_value("Rp 1,000")
    assert normalize_value("4.50") == normalize_value(4.5)
    assert normalize_value("4.5") != normalize_value("4.51")
    assert normalize_value("60.000") == normalize_value("60,000") == normalize_value("Rp 60.000") == "60000"


def test_flatten_drops_indexes_and_no_values() -> None:
    doc = {
        "menu": [{"name": "Tea", "price": "3"}, {"name": "Tea", "price": None}],
        "total": {"total_price": "3.00"},
        "tax": "",
    }
    assert flatten(doc) == Counter(
        {("menu.name", "tea"): 2, ("menu.price", "3"): 1, ("total.total_price", "3"): 1}
    )


def test_flatten_ignores_list_order() -> None:
    a = {"menu": [{"name": "A"}, {"name": "B"}]}
    b = {"menu": [{"name": "b"}, {"name": "a"}]}
    assert flatten(a) == flatten(b)


def test_schema_field_types() -> None:
    schema = {"menu": [{"name": "text", "price": "number"}], "total": "number", "date": "date"}
    assert schema_field_types(schema) == {
        "menu.name": "list item",
        "menu.price": "list item",
        "total": "number",
        "date": "date",
    }
