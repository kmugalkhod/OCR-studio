"""Deterministic fakes used when MOCK_MODELS=1 (ADR-0005). No network, no MLX.

MockPredictor finds the gold label of a known image by content hash in the registry and perturbs it with a
seed derived from (model id, image hash), so models score differently but every call repeats exactly.
Trained runs are perturbed least, then Claude, then base models. Unknown images get a schema-shaped sample.
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
import threading
from pathlib import Path
from typing import Any

from app.core import infer, registry
from app.core.config import Settings, get_settings
from app.core.infer import Prediction
from app.core.prompting import render_answer, render_prompt

# Share of leaf values changed, by model kind. Ordered so the eval story holds: run < claude < base.
ERROR_RATES = {"run": 0.06, "claude": 0.15, "local": 0.35}
# Share of outputs wrapped in a markdown fence (repairable), and share that are truncated (invalid JSON).
FENCE_RATES = {"run": 0.0, "claude": 0.05, "local": 0.2}
BROKEN_RATES = {"run": 0.0, "claude": 0.0, "local": 0.03}
BASE_LATENCY_MS = {"run": 900.0, "claude": 2200.0, "local": 850.0}
# Fields the second (temperature 0.7) labelling pass changes, so double-pass labelling flags disagreements.
DISAGREE_RATE = 0.12

DEFAULT_SUGGESTED_SCHEMA: dict[str, Any] = {
    "menu": [{"nm": "text", "cnt": "number", "price": "number"}],
    "sub_total": {"subtotal_price": "text", "tax_price": "text"},
    "total": {"total_price": "text", "cashprice": "text", "changeprice": "text"},
}

_hash_cache: dict[str, tuple[float, int, str]] = {}
_hash_lock = threading.Lock()


def file_hash(path: Path) -> str:
    """sha256 of a file's bytes, cached by (path, mtime, size)."""
    stat = path.stat()
    key = str(path.resolve())
    with _hash_lock:
        cached = _hash_cache.get(key)
        if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
            return cached[2]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with _hash_lock:
        _hash_cache[key] = (stat.st_mtime, stat.st_size, digest)
    return digest


def _row_image_candidates(settings: Settings, dataset_id: str, image_path: str) -> list[Path]:
    p = Path(image_path)
    if p.is_absolute():
        return [p]
    ds = Path(settings.paths.datasets) / dataset_id
    return [Path(settings.paths.data_root) / p, ds / p, ds / "images" / p]


def find_gold(image_path: Path, settings: Settings | None = None) -> dict[str, Any] | None:
    """Gold fields of the registry row whose image has the same content as `image_path`, else None."""
    settings = settings or get_settings()
    target = image_path.resolve()
    target_hash = file_hash(target)
    rows = (
        registry.connect(settings)
        .execute(
            "SELECT dataset_id, image_path, fields_json FROM rows WHERE fields_json IS NOT NULL ORDER BY id"
        )
        .fetchall()
    )
    for row in rows:
        for candidate in _row_image_candidates(settings, row["dataset_id"], row["image_path"]):
            if not candidate.is_file():
                continue
            if candidate.resolve() == target or file_hash(candidate) == target_hash:
                try:
                    fields = json.loads(row["fields_json"])
                except json.JSONDecodeError:
                    return None
                return fields if isinstance(fields, dict) else None
            break
    return None


def sample_from_schema(schema: Any) -> Any:
    """A plausible value shaped like the schema template (for images the registry does not know)."""
    if isinstance(schema, dict):
        return {key: sample_from_schema(value) for key, value in schema.items()}
    if isinstance(schema, list):
        return [sample_from_schema(schema[0])] if schema else []
    if schema == "number":
        return "12.50"
    return "Sample"


def _perturb_value(value: Any, rng: random.Random) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int | float):
        return value + rng.choice([1, -1, 10])
    text = str(value)
    digits = [i for i, ch in enumerate(text) if ch.isdigit()]
    if digits:
        i = rng.choice(digits)
        return text[:i] + str((int(text[i]) + rng.randint(1, 9)) % 10) + text[i + 1 :]
    if len(text) > 1:
        return text[:-1] if rng.random() < 0.5 else text.upper()
    return text + "x"


def perturb(fields: Any, rate: float, rng: random.Random) -> Any:
    """Copy of `fields` with about `rate` of its leaf values changed (and list items occasionally dropped)."""
    if isinstance(fields, dict):
        return {key: perturb(value, rate, rng) for key, value in fields.items()}
    if isinstance(fields, list):
        items = [perturb(item, rate, rng) for item in fields]
        if len(items) > 1 and rng.random() < rate / 3:
            items.pop(rng.randrange(len(items)))
        return items
    return _perturb_value(fields, rng) if rng.random() < rate else fields


def _kind(model_id: str) -> str:
    if model_id.startswith("run:"):
        return "run"
    return "claude" if model_id == "claude" else "local"


def _rng(*parts: str) -> random.Random:
    seed = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return random.Random(int(seed[:16], 16))


class MockPredictor:
    """Deterministic stand-in for a local VLM or a trained run."""

    def __init__(self, model_id: str, settings: Settings | None = None) -> None:
        self.model_id = model_id
        self.settings = settings or get_settings()
        self.kind = _kind(model_id)

    def fields_for(self, image_path: Path, schema: dict[str, Any], salt: str = "") -> dict[str, Any]:
        """The (perturbed) fields this model 'reads' from the image."""
        gold = find_gold(image_path, self.settings)
        base = gold if gold is not None else sample_from_schema(schema)
        rng = _rng(self.model_id, file_hash(image_path), salt)
        return perturb(copy.deepcopy(base), ERROR_RATES[self.kind], rng)

    def predict(
        self, image_path: Path, schema: dict[str, Any], *, temperature: float | None = None
    ) -> Prediction:
        """Return deterministic JSON text, sometimes fenced or truncated like a real small model.

        Like MLXPredictor, a local model (base or run) raises InferenceBusyError while local inference is
        blocked (training on a small tier), checked on every call, not only when the predictor was made.
        """
        reason = infer.local_block_reason()
        if reason and self.kind != "claude":
            raise infer.InferenceBusyError(reason)
        image_path = Path(image_path)
        fields = self.fields_for(image_path, schema)
        text = render_answer(fields)
        style = _rng(self.model_id, file_hash(image_path), "style").random()
        if style < BROKEN_RATES[self.kind]:
            text = text[: max(1, len(text) // 2)]
        elif style < BROKEN_RATES[self.kind] + FENCE_RATES[self.kind]:
            text = f"```json\n{text}\n```"
        jitter = _rng(self.model_id, file_hash(image_path), "latency").uniform(0.8, 1.2)
        return Prediction(
            text=text,
            model=self.model_id,
            latency_ms=round(BASE_LATENCY_MS[self.kind] * jitter, 1),
            tokens_in=len(render_prompt(schema)) // 4 + 1000,
            tokens_out=max(1, len(text) // 4),
        )


class MockClaude:
    """Deterministic stand-in for ClaudeClient: OCR, double-pass labelling and schema suggestion."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._predictor = MockPredictor("claude", self.settings)

    def ocr(self, image_path: Path, schema: dict[str, Any], *, temperature: float = 0.0) -> Prediction:
        """OCR as Claude would, deterministic per image."""
        return self._predictor.predict(Path(image_path), schema, temperature=temperature)

    def label(self, image_path: Path, schema: dict[str, Any], *, temperature: float = 0.0) -> Prediction:
        """Label an image. A non-zero temperature changes a deterministic subset of fields."""
        first = self.ocr(image_path, schema, temperature=0.0)
        if not temperature:
            return first
        fields = self._predictor.fields_for(Path(image_path), schema)
        rng = _rng("claude", file_hash(Path(image_path)), f"t={temperature}")
        text = render_answer(perturb(fields, DISAGREE_RATE, rng))
        return Prediction(text, "claude", first.latency_ms, first.tokens_in, max(1, len(text) // 4))

    def suggest_schema(self, image_paths: list[Path]) -> Prediction:
        """Propose a template: the union of known gold keys as type names, else a CORD-like default."""
        schema: dict[str, Any] = {}
        for path in image_paths:
            gold = find_gold(Path(path), self.settings)
            if gold:
                _merge_template(schema, _template_of(gold))
        text = render_answer(schema or DEFAULT_SUGGESTED_SCHEMA)
        return Prediction(text, "claude", 1500.0, 1600 * max(1, len(image_paths)), max(1, len(text) // 4))


def _template_of(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _template_of(v) for k, v in value.items()}
    if isinstance(value, list):
        merged: dict[str, Any] = {}
        for item in value:
            if isinstance(item, dict):
                _merge_template(merged, _template_of(item))
        return [merged] if merged else ["text"]
    if isinstance(value, int | float) and not isinstance(value, bool):
        return "number"
    return "text"


def _merge_template(into: dict[str, Any], other: Any) -> None:
    if not isinstance(other, dict):
        return
    for key, value in other.items():
        if key in into and isinstance(into[key], dict) and isinstance(value, dict):
            _merge_template(into[key], value)
        else:
            into.setdefault(key, value)
