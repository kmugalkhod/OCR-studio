from __future__ import annotations

import pytest

from app.core.schema import (
    DEFAULT_CORD_SCHEMA,
    LIST_ITEM,
    SchemaError,
    check_template,
    compile_schema,
    infer_template,
)


def test_cord_template_field_paths_and_types() -> None:
    compiled = compile_schema(DEFAULT_CORD_SCHEMA)
    listed = [(f.path, f.type, f.item_type, f.group) for f in compiled.fields]
    assert listed == [
        ("menu[].name", LIST_ITEM, "text", "menu"),
        ("menu[].count", LIST_ITEM, "number", "menu"),
        ("menu[].price", LIST_ITEM, "number", "menu"),
        ("subtotal", "number", None, None),
        ("tax", "number", None, None),
        ("total", "number", None, None),
    ]


def test_nested_object_and_date_paths() -> None:
    compiled = compile_schema({"vendor": {"name": "text", "date": "date"}, "lines": [{"sku": "text"}]})
    assert [(f.path, f.type) for f in compiled.fields] == [
        ("vendor.name", "text"),
        ("vendor.date", "date"),
        ("lines[].sku", LIST_ITEM),
    ]


@pytest.mark.parametrize(
    ("template", "fragment"),
    [
        ([], "must be a JSON object"),
        ({}, "no fields"),
        ({"total": "money"}, "unknown type 'money'"),
        ({"menu": []}, "exactly one object"),
        ({"menu": [{"a": "text"}, {"b": "text"}]}, "exactly one object"),
        ({"menu": ["text"]}, "exactly one object"),
        ({"menu": [{"sub": [{"x": "text"}]}]}, "lists inside list items"),
        ({"vendor": {}}, "at least one field"),
        ({"total": 3}, "expected a type name"),
        ({"bad.key": "text"}, "field names"),
    ],
)
def test_invalid_templates_give_clear_errors(template: object, fragment: str) -> None:
    errors = check_template(template)
    assert errors and any(fragment in e for e in errors), errors
    with pytest.raises(SchemaError) as info:
        compile_schema(template)
    assert fragment in str(info.value)


def test_check_template_reports_every_problem() -> None:
    errors = check_template({"a": "money", "b": [], "c": "text"})
    assert len(errors) == 2


def test_valid_cord_label_passes_including_receipt_number_text_and_nulls() -> None:
    compiled = compile_schema(DEFAULT_CORD_SCHEMA)
    label = {
        "menu": [
            {"name": "REAL GANACHE", "count": "1", "price": "16,500"},
            {"name": "EGG TART", "count": "2 x", "price": "Rp. 13.000"},
            {"name": "TEA", "count": 1, "price": 9000.5},
        ],
        "subtotal": None,
        "tax": None,
        "total": "45,500",
    }
    assert compiled.validate(label) == []


def test_wrong_types_missing_and_extra_fields_are_reported() -> None:
    compiled = compile_schema(DEFAULT_CORD_SCHEMA)
    errors = compiled.validate(
        {
            "menu": [{"name": 5, "count": "one", "price": "1"}, "oops"],
            "subtotal": True,
            "total": {"x": 1},
            "store": "ACME",
        }
    )
    assert "'menu[0].name': expected text, got a number" in errors
    assert "'menu[0].count': expected a number, got 'one'" in errors
    assert "'menu[1]': expected an object, got text" in errors
    assert "'subtotal': expected a number, got a boolean" in errors
    assert "missing field 'tax'" in errors
    assert "'total': expected a number, got an object" in errors
    assert "unexpected field 'store'" in errors
    assert len(errors) == 7


def test_missing_and_extra_fields_inside_list_items() -> None:
    compiled = compile_schema(DEFAULT_CORD_SCHEMA)
    errors = compiled.validate(
        {"menu": [{"name": "A", "price": "1", "qty": 2}], "subtotal": None, "tax": None, "total": None}
    )
    assert errors == ["missing field 'menu[0].count'", "unexpected field 'menu[0].qty'"]


def test_list_field_must_be_a_list_and_label_must_be_object() -> None:
    compiled = compile_schema(DEFAULT_CORD_SCHEMA)
    assert "'menu': expected a list, got an object" in compiled.validate(
        {"menu": {"name": "A"}, "subtotal": None, "tax": None, "total": None}
    )
    assert compiled.validate(["x"]) == ["label must be a JSON object, got a list"]


def test_dates() -> None:
    compiled = compile_schema({"date": "date"})
    assert compiled.validate({"date": "2026-12-19"}) == []
    assert compiled.validate({"date": "19 Dec 2026 10:30"}) == []
    assert compiled.validate({"date": "soon"}) == ["'date': expected a date, got 'soon'"]
    assert compiled.validate({"date": 20261219}) == ["'date': expected a date, got a number"]


def test_infer_template_from_labels() -> None:
    template = infer_template(
        [
            {"store": "A", "total": 10, "items": [{"name": "x", "qty": 1}], "note": None},
            {"store": "B", "total": "12.00", "items": [{"name": "y", "qty": 2}], "note": "hi"},
        ]
    )
    assert template == {
        "store": "text",
        "total": "text",
        "items": [{"name": "text", "qty": "number"}],
        "note": "text",
    }
    assert compile_schema(template).validate(
        {"store": "C", "total": "1", "items": [], "note": None}
    ) == []
    assert infer_template([]) == DEFAULT_CORD_SCHEMA
