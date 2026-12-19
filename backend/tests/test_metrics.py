from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.evaluate import (
    Score,
    by_type,
    claude_cost_per_1k,
    deltas,
    latency_stats,
    local_cost_per_1k,
    micro,
    percentile,
    quality_gates,
    score_documents,
    throughput_per_min,
    valid_json_rate,
)
from app.core.normalize import schema_field_types

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "golden_metrics.json").read_text(encoding="utf-8"))


def _rounded(score: Score) -> dict[str, float | int]:
    return {k: round(v, 6) if isinstance(v, float) else v for k, v in score.to_dict().items()}


def _golden_scores() -> dict[str, Score]:
    pairs = [(p["gold"], p["pred"]) for p in GOLDEN["pairs"]]
    return score_documents(pairs, GOLDEN["field_types"].keys())


def test_golden_fixture_has_ten_pairs() -> None:
    assert len(GOLDEN["pairs"]) == 10


def test_golden_per_field_reproduced_exactly() -> None:
    per_field = _golden_scores()
    assert {f: _rounded(s) for f, s in per_field.items()} == GOLDEN["expected"]["per_field"]


def test_golden_micro_reproduced_exactly() -> None:
    assert _rounded(micro(_golden_scores())) == GOLDEN["expected"]["micro"]


def test_golden_by_type_reproduced_exactly() -> None:
    groups = by_type(_golden_scores(), GOLDEN["field_types"])
    assert {k: _rounded(s) for k, s in groups.items()} == GOLDEN["expected"]["by_type"]


def test_field_types_from_schema_match_fixture() -> None:
    assert schema_field_types(GOLDEN["schema"]) == GOLDEN["field_types"]


def test_list_order_does_not_matter() -> None:
    gold = {"menu": [{"name": "A", "price": "1"}, {"name": "B", "price": "2"}, {"name": "C", "price": "3"}]}
    pred = {"menu": list(reversed(gold["menu"]))}
    scores = score_documents([(gold, pred)])
    assert all(s.f1 == 1.0 for s in scores.values())


def test_thousands_value_matches_number() -> None:
    scores = score_documents([({"total": "1,000.00"}, {"total": 1000})])
    assert scores["total"] == Score(1, 1, 1)


def test_undefined_metrics_are_zero_with_counts() -> None:
    scores = score_documents([({"a": None}, None)], ["a"])
    assert scores["a"].to_dict() == {
        "tp": 0,
        "pred": 0,
        "gold": 0,
        "precision": 0.0,
        "recall": 0.0,
        "f1": 0.0,
    }


def test_schema_fields_always_listed() -> None:
    assert set(score_documents([], ["store", "total"])) == {"store", "total"}


def test_valid_json_rate() -> None:
    assert valid_json_rate([True, True, False, True]) == 0.75
    assert valid_json_rate([]) == 0.0


def test_percentile_and_latency() -> None:
    values = [float(v) for v in range(1, 21)]  # 1..20
    assert percentile(values, 95) == pytest.approx(19.05)  # rank 18.05 between 19 and 20
    assert percentile([5.0], 95) == 5.0
    assert percentile([], 95) == 0.0
    assert latency_stats([100.0, 200.0, 300.0]) == {"mean_ms": 200.0, "p95_ms": pytest.approx(290.0)}


def test_throughput() -> None:
    assert throughput_per_min(30, 60.0) == 30.0
    assert throughput_per_min(5, 0) == 0.0


def test_local_cost_formula(settings: Settings) -> None:
    prices = settings.prices.model_copy(update={"mac_usd_per_hour": 0.36})
    # 0.36 $/h × (2 s / 3600) h/doc × 1000 docs = $0.20
    assert local_cost_per_1k(prices, 2.0) == pytest.approx(0.2)


def test_claude_cost_formula(settings: Settings) -> None:
    prices = settings.prices.model_copy(
        update={"claude_usd_per_m_input": 3.0, "claude_usd_per_m_output": 15.0}
    )
    # (1600 × 3 + 400 × 15) / 1e6 = $0.0108 per doc → $10.80 per 1,000
    assert claude_cost_per_1k(prices, 1600, 400) == pytest.approx(10.8)


def test_deltas() -> None:
    trained = {"micro_f1": 0.8, "latency_ms": 900.0, "cost_per_1k": 0.25}
    base = {"micro_f1": 0.5, "latency_ms": 850.0, "cost_per_1k": 0.24}
    assert deltas(trained, base) == pytest.approx({"micro_f1": 0.3, "latency_ms": 50.0, "cost_per_1k": 0.01})
    assert deltas(trained, None) is None


FIELDS = ["store", "total"]
TABLE = {"store": {"f1": 0.9}, "total": {"f1": 0.8}}


def test_gates_pass() -> None:
    result = quality_gates(
        {"valid_json": 0.97, "micro_f1": 0.8, "per_field": TABLE}, {"micro_f1": 0.5}, FIELDS, 0.95
    )
    assert result.passed and result.reasons == []
    assert result.to_dict()["gates_passed"] is True


def test_gate_with_missing_field_fails_with_reason() -> None:
    table = {"store": {"f1": 0.9}}
    result = quality_gates(
        {"valid_json": 1.0, "micro_f1": 0.8, "per_field": table}, {"micro_f1": 0.5}, FIELDS, 0.95
    )
    assert not result.passed
    assert result.reasons == ["all_fields_present: missing from the per-field table: total"]


def test_gates_fail_on_low_valid_json_and_not_beating_base() -> None:
    result = quality_gates(
        {"valid_json": 0.9, "micro_f1": 0.5, "per_field": TABLE}, {"micro_f1": 0.5}, FIELDS, 0.95
    )
    assert [c["name"] for c in result.checks if not c["passed"]] == ["valid_json", "beats_base"]
    assert len(result.reasons) == 2


def test_gate_without_base_fails() -> None:
    result = quality_gates({"valid_json": 1.0, "micro_f1": 0.9, "per_field": TABLE}, None, FIELDS, 0.95)
    assert not result.passed and "no base model" in result.reasons[0]
