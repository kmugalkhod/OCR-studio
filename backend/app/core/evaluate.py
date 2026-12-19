"""Evaluation metrics (FR-31, FR-34, FR-36): field P/R/F1, micro-F1, by-type, latency, cost, deltas, gates.

Matching is multiset intersection per field path over normalised values (see normalize.py). Precision, recall
and F1 are 0 when undefined, and the raw counts are always reported alongside. Report files, worst samples and
the eval job build on these functions.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from app.core.config import PricesConfig
from app.core.normalize import flatten

OTHER_TYPE = "other"


@dataclass(frozen=True)
class Score:
    """Counts and derived P/R/F1 for a field, a type group, or all fields."""

    tp: int
    pred: int
    gold: int

    @property
    def precision(self) -> float:
        """TP / predicted, 0 when nothing was predicted."""
        return self.tp / self.pred if self.pred else 0.0

    @property
    def recall(self) -> float:
        """TP / gold, 0 when there is no gold value."""
        return self.tp / self.gold if self.gold else 0.0

    @property
    def f1(self) -> float:
        """Harmonic mean of P and R (= 2TP / (pred + gold)), 0 when undefined."""
        total = self.pred + self.gold
        return 2 * self.tp / total if total else 0.0

    def __add__(self, other: Score) -> Score:
        return Score(self.tp + other.tp, self.pred + other.pred, self.gold + other.gold)

    def to_dict(self) -> dict[str, float | int]:
        """Counts plus precision, recall and F1."""
        return {**asdict(self), "precision": self.precision, "recall": self.recall, "f1": self.f1}


ZERO = Score(0, 0, 0)


def score_document(gold: Any, pred: Any) -> dict[str, Score]:
    """Per-field scores for one document. A None (invalid) prediction predicts nothing."""
    gold_pairs = flatten(gold) if gold is not None else Counter()
    pred_pairs = flatten(pred) if isinstance(pred, dict) else Counter()
    overlap = gold_pairs & pred_pairs
    fields = {path for path, _ in gold_pairs} | {path for path, _ in pred_pairs}
    scores = {}
    for field in fields:
        scores[field] = Score(
            tp=sum(n for (p, _), n in overlap.items() if p == field),
            pred=sum(n for (p, _), n in pred_pairs.items() if p == field),
            gold=sum(n for (p, _), n in gold_pairs.items() if p == field),
        )
    return scores


def score_documents(pairs: Iterable[tuple[Any, Any]], schema_fields: Iterable[str] = ()) -> dict[str, Score]:
    """Per-field scores summed over documents. Every schema field appears, even with zero counts.

    Fields that only occur in predictions (outside the schema) are kept: they are false positives.
    """
    totals: dict[str, Score] = {field: ZERO for field in schema_fields}
    for gold, pred in pairs:
        for field, score in score_document(gold, pred).items():
            totals[field] = totals.get(field, ZERO) + score
    return totals


def micro(per_field: Mapping[str, Score]) -> Score:
    """Pooled counts over all fields (micro-averaging)."""
    return sum(per_field.values(), ZERO)


def by_type(per_field: Mapping[str, Score], field_types: Mapping[str, str]) -> dict[str, Score]:
    """Scores grouped by field type (`text`, `number`, `date`, `list item`); unmapped fields go to `other`."""
    groups: dict[str, Score] = {}
    for field, score in per_field.items():
        kind = field_types.get(field, OTHER_TYPE)
        groups[kind] = groups.get(kind, ZERO) + score
    return groups


def valid_json_rate(valid: Sequence[bool]) -> float:
    """Share of predictions that parsed as JSON objects (0 for no predictions)."""
    return sum(1 for v in valid if v) / len(valid) if valid else 0.0


def percentile(values: Sequence[float], q: float) -> float:
    """Percentile with linear interpolation between closest ranks (numpy's default); 0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def latency_stats(latencies_ms: Sequence[float]) -> dict[str, float]:
    """Mean and P95 latency in milliseconds."""
    mean = sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0
    return {"mean_ms": mean, "p95_ms": percentile(latencies_ms, 95)}


def throughput_per_min(docs: int, seconds: float) -> float:
    """Documents per minute over a wall-clock duration (0 when no time elapsed)."""
    return docs * 60 / seconds if seconds > 0 else 0.0


def local_cost_per_1k(prices: PricesConfig, seconds_per_doc: float) -> float:
    """Local cost per 1,000 docs = Mac $/hour × hours per doc × 1000."""
    return prices.mac_usd_per_hour * (seconds_per_doc / 3600) * 1000


def claude_cost_per_1k(prices: PricesConfig, tokens_in_per_doc: float, tokens_out_per_doc: float) -> float:
    """Claude cost per 1,000 docs = (in tokens × in price + out tokens × out price) per doc × 1000."""
    per_doc = (
        tokens_in_per_doc * prices.claude_usd_per_m_input
        + tokens_out_per_doc * prices.claude_usd_per_m_output
    ) / 1_000_000
    return per_doc * 1000


DELTA_KEYS = ("micro_f1", "latency_ms", "cost_per_1k")


def deltas(model: Mapping[str, float], reference: Mapping[str, float] | None) -> dict[str, float] | None:
    """Model minus reference for micro-F1, latency and cost; None without a reference."""
    if reference is None:
        return None
    return {key: model[key] - reference[key] for key in DELTA_KEYS if key in model and key in reference}


@dataclass(frozen=True)
class GateResult:
    """Outcome of the quality gates (FR-36)."""

    passed: bool
    reasons: list[str]
    checks: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        """JSON view: gates_passed, reasons and each check."""
        return {"gates_passed": self.passed, "reasons": self.reasons, "checks": self.checks}


def quality_gates(
    trained: Mapping[str, Any],
    base: Mapping[str, Any] | None,
    schema_fields: Iterable[str],
    valid_json_min: float,
) -> GateResult:
    """Gates for a trained run: valid JSON ≥ min, micro-F1 > base, every schema field in the per-field table.

    `trained` and `base` hold `valid_json` (0..1), `micro_f1` and `per_field` (field → metrics). A missing
    field or a missing base is a failure, never skipped.
    """
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": passed, "detail": detail})

    valid = float(trained.get("valid_json", 0.0))
    check("valid_json", valid >= valid_json_min, f"valid JSON {valid:.1%} (minimum {valid_json_min:.0%})")

    if base is None:
        check("beats_base", False, "no base model in this eval to compare against")
    else:
        t, b = float(trained.get("micro_f1", 0.0)), float(base.get("micro_f1", 0.0))
        check("beats_base", t > b, f"micro-F1 {t:.3f} vs base {b:.3f}")

    table = trained.get("per_field") or {}
    missing = [field for field in schema_fields if field not in table]
    detail = (
        f"missing from the per-field table: {', '.join(missing)}" if missing else "all schema fields present"
    )
    check("all_fields_present", not missing, detail)

    reasons = [f"{c['name']}: {c['detail']}" for c in checks if not c["passed"]]
    return GateResult(passed=not reasons, reasons=reasons, checks=checks)
