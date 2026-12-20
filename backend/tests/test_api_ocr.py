from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import jpg_bytes, pdf_bytes, png_bytes
from PIL import Image

from app.core import infer, registry
from app.core.config import Settings
from app.core.infer import Prediction
from app.core.schema import DEFAULT_CORD_SCHEMA

GOLD = {
    "menu": [
        {"name": "TEA", "count": "1", "price": "8,000"},
        {"name": "CAKE", "count": "2", "price": "20,000"},
    ],
    "subtotal": "28,000",
    "tax": "2,800",
    "total": "30,800",
}
RESPONSE_KEYS = {"fields", "raw", "valid", "errors", "latency_ms", "tokens", "model"}


@pytest.fixture(autouse=True)
def _unblock() -> None:
    infer.set_local_block(None)
    infer.unload()
    yield
    infer.set_local_block(None)
    infer.unload()


@pytest.fixture
def cord_image(settings: Settings) -> bytes:
    """A labelled CORD-style dataset row; returns the image bytes (mocks find the gold by content)."""
    blob = png_bytes((12, 34, 56), (16, 16))
    folder = Path(settings.paths.datasets) / "ds1" / "images"
    folder.mkdir(parents=True)
    (folder / "r1.png").write_bytes(blob)
    conn = registry.connect(settings)
    conn.execute(
        "INSERT INTO datasets VALUES ('ds1', 'cord', ?, '2026-12-19', NULL, 'cord')",
        (json.dumps(DEFAULT_CORD_SCHEMA),),
    )
    conn.execute(
        "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, source, verified)"
        " VALUES ('r1', 'ds1', 'images/r1.png', 'test', ?, 'labeled', 'import', 1)",
        (json.dumps(GOLD),),
    )
    return blob


def _ocr(client: TestClient, blob: bytes, model_id: str, name: str = "r.png", **form: str):
    return client.post(
        "/api/ocr",
        data={"model_id": model_id, **form},
        files={"file": (name, blob, "application/octet-stream")},
    )


# ---- POST /api/ocr ----


@pytest.mark.parametrize("model_id", ["base", "qwen2-vl-2b-4bit", "claude"])
def test_ocr_full_response_shape_under_mocks(client: TestClient, cord_image: bytes, model_id: str) -> None:
    res = _ocr(client, cord_image, model_id)
    assert res.status_code == 200, res.text
    body = res.json()
    assert RESPONSE_KEYS <= set(body)
    assert body["model"] == model_id
    assert isinstance(body["raw"], str) and body["raw"]
    assert body["latency_ms"] > 0
    assert body["tokens"]["input"] > 0 and body["tokens"]["output"] > 0
    assert body["tokens"]["total"] == body["tokens"]["input"] + body["tokens"]["output"]
    assert body["schema_source"] == "default" and body["page"] is None
    if body["fields"] is not None:
        assert set(body["fields"]) == set(DEFAULT_CORD_SCHEMA)
        assert body["valid"] is (body["errors"] == [])
    assert (body["cost_usd"] is not None) is (model_id == "claude")


def test_ocr_is_deterministic_and_reads_the_gold_under_mocks(client: TestClient, cord_image: bytes) -> None:
    first = _ocr(client, cord_image, "claude").json()
    assert first == _ocr(client, cord_image, "claude").json()
    # The mock starts from the gold label of the same image (found by content hash), so the shape matches it.
    assert len(first["fields"]["menu"]) in (1, 2)
    assert first["fields"] != {
        "menu": [{"name": "Sample", "count": "12.50", "price": "12.50"}],
        "subtotal": "12.50",
        "tax": "12.50",
        "total": "12.50",
    }


def test_ocr_uses_the_dataset_schema(client: TestClient, settings: Settings, cord_image: bytes) -> None:
    registry.connect(settings).execute(
        "UPDATE datasets SET schema_json = ? WHERE id = 'ds1'", (json.dumps({"total": "number"}),)
    )
    body = _ocr(client, png_bytes((1, 1, 1)), "claude", dataset_id="ds1").json()
    assert body["schema_source"] == "dataset"
    assert set(body["fields"]) == {"total"}
    assert _ocr(client, cord_image, "claude", dataset_id="nope").status_code == 404
    assert _ocr(client, cord_image, "claude", dataset_id="../x").status_code == 404


class FixedPredictor:
    def __init__(self, text: str) -> None:
        self.text = text
        self.seen: list[Path] = []

    def predict(self, image_path: Path, schema: dict, *, temperature: float | None = None) -> Prediction:
        self.seen.append(Path(image_path))
        self.size = Image.open(image_path).size
        return Prediction(self.text, "base", 12.0, 100, 10)


def test_reply_failing_the_schema_is_invalid_with_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FixedPredictor('{"menu": [], "subtotal": null, "tax": null, "total": "abc", "store": "X"}')
    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: fake)
    body = _ocr(client, png_bytes(), "base").json()
    assert body["valid"] is False
    assert body["fields"]["total"] == "abc"
    assert "'total': expected a number, got 'abc'" in body["errors"]
    assert "unexpected field 'store'" in body["errors"]


def test_unparseable_reply_gives_null_fields_and_raw(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FixedPredictor('{"menu": [{"name": "TEA"')
    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: fake)
    body = _ocr(client, png_bytes(), "base").json()
    assert body["fields"] is None and body["valid"] is False
    assert body["raw"] == '{"menu": [{"name": "TEA"'
    assert body["errors"] == ["Output is not a JSON object"]


def test_fenced_reply_is_repaired(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    text = '```json\n{"menu": [], "subtotal": null, "tax": null, "total": "1"}\n```'
    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: FixedPredictor(text))
    body = _ocr(client, png_bytes(), "base").json()
    assert body["valid"] is True and body["repaired"] is True and body["raw"] == text


def test_pdf_upload_uses_page_one(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FixedPredictor('{"menu": [], "subtotal": null, "tax": null, "total": null}')
    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: fake)
    res = _ocr(client, pdf_bytes(3), "base", name="doc.pdf")
    assert res.status_code == 200, res.text
    assert res.json()["page"] == 1
    assert fake.seen[0].name == "page_1.png"
    assert fake.size[0] > 72  # rendered at pdf_dpi, not the 72 pt page size


def test_pdf_upload_under_mocks(client: TestClient) -> None:
    res = _ocr(client, pdf_bytes(2), "claude", name="doc.pdf")
    assert res.status_code == 200 and res.json()["page"] == 1


def test_jpg_upload(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FixedPredictor('{"total": null}')
    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: fake)
    assert _ocr(client, jpg_bytes(), "base", name="a.jpg").status_code == 200
    assert fake.seen[0].suffix == ".jpg"


def test_bad_inputs(client: TestClient, cord_image: bytes) -> None:
    assert _ocr(client, b"not an image", "claude").status_code == 400
    assert _ocr(client, b"", "claude").status_code == 400
    res = _ocr(client, cord_image, "gpt-4o")
    assert res.status_code == 400 and "Unknown model" in res.json()["detail"]
    assert client.post("/api/ocr", data={"model_id": "claude"}).status_code == 422


def test_too_large_is_413(client: TestClient, settings: Settings, cord_image: bytes) -> None:
    settings.limits.max_upload_mb = 0
    assert _ocr(client, cord_image, "claude").status_code == 413


def test_local_model_is_409_while_training_on_small_tier(
    client: TestClient, settings: Settings, cord_image: bytes
) -> None:
    assert infer.training_started(16, settings) is True
    res = _ocr(client, cord_image, "base")
    assert res.status_code == 409 and "Training in progress" in res.json()["detail"]
    assert _ocr(client, cord_image, "claude").status_code == 200
    infer.training_finished()
    assert _ocr(client, cord_image, "base").status_code == 200


def test_training_on_large_tier_does_not_block(settings: Settings) -> None:
    assert infer.training_started(64, settings) is False
    assert infer.local_block_reason() is None
    assert infer.training_block_reason(None, settings) is not None  # unknown memory counts as small


def test_unavailable_local_model_is_503(
    client: TestClient, cord_image: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    monkeypatch.setattr(infer.platform, "machine", lambda: "x86_64")
    res = _ocr(client, cord_image, "base")
    assert res.status_code == 503 and "Apple Silicon" in res.json()["detail"]


def test_model_failure_is_502_without_details(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    class Boom:
        def predict(self, *a: object, **k: object) -> Prediction:
            raise RuntimeError("secret-key-in-message")

    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: Boom())
    res = _ocr(client, png_bytes(), "claude")
    assert res.status_code == 502
    assert "secret" not in res.text


# ---- MLX predictor with a fake mlx_vlm module (MLX itself is never imported) ----


@pytest.fixture
def fake_mlx(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> dict:
    calls: dict = {"load": [], "generate": 0}
    mod = types.ModuleType("mlx_vlm")
    prompt_utils = types.ModuleType("mlx_vlm.prompt_utils")

    def load(repo: str, **kwargs: str):
        calls["load"].append((repo, kwargs.get("adapter_path")))
        return types.SimpleNamespace(config={"repo": repo}), object()

    def generate(model, processor, prompt, images, **kwargs):
        calls["generate"] += 1
        calls["last"] = {"prompt": prompt, "images": images, **kwargs}
        return types.SimpleNamespace(
            text='{"menu": [], "subtotal": null, "tax": null, "total": "9"}',
            prompt_tokens=321,
            generation_tokens=12,
        )

    mod.load, mod.generate = load, generate
    prompt_utils.apply_chat_template = lambda processor, config, prompt, num_images=1: f"<chat>{prompt}"
    monkeypatch.setitem(sys.modules, "mlx_vlm", mod)
    monkeypatch.setitem(sys.modules, "mlx_vlm.prompt_utils", prompt_utils)
    monkeypatch.setenv("MOCK_MODELS", "0")
    monkeypatch.setattr(infer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(infer.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(infer, "mlx_installed", lambda: True)
    return calls


def test_mlx_predictor_loads_once_and_reports_usage(
    settings: Settings, fake_mlx: dict, tmp_path: Path
) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(png_bytes())
    predictor = infer.get_predictor("base", settings)
    assert isinstance(predictor, infer.MLXPredictor)
    first = predictor.predict(image, DEFAULT_CORD_SCHEMA)
    infer.get_predictor("qwen2-vl-2b-4bit", settings).predict(image, DEFAULT_CORD_SCHEMA)
    assert fake_mlx["load"] == [("mlx-community/Qwen2-VL-2B-Instruct-4bit", None)]  # cached
    assert fake_mlx["generate"] == 2
    assert (first.tokens_in, first.tokens_out) == (321, 12)
    assert first.model == "base" and first.latency_ms >= 0
    assert fake_mlx["last"]["images"] == [str(image)]
    assert fake_mlx["last"]["max_tokens"] == settings.inference.max_new_tokens
    assert fake_mlx["last"]["temperature"] == settings.inference.temperature
    assert '"subtotal"' in fake_mlx["last"]["prompt"]
    assert infer.resident_key() == ("mlx-community/Qwen2-VL-2B-Instruct-4bit", None)


def test_mlx_predictor_swaps_to_run_adapter(settings: Settings, fake_mlx: dict, tmp_path: Path) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(png_bytes())
    registry.connect(settings).execute("INSERT INTO datasets VALUES ('d', 'd', '{}', 'x', NULL, 'upload')")
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES ('run7', 'd', 'qwen2-vl-2b-4bit', 'done', 'x')"
    )
    with pytest.raises(infer.ModelUnavailableError, match="Adapter"):
        infer.get_predictor("run:run7", settings).predict(image, DEFAULT_CORD_SCHEMA)
    adapter_dir = Path(settings.paths.runs) / "run7"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapters.safetensors").write_bytes(b"x")
    infer.get_predictor("base", settings).predict(image, DEFAULT_CORD_SCHEMA)
    infer.get_predictor("run:run7", settings).predict(image, DEFAULT_CORD_SCHEMA)
    assert fake_mlx["load"] == [
        ("mlx-community/Qwen2-VL-2B-Instruct-4bit", None),
        ("mlx-community/Qwen2-VL-2B-Instruct-4bit", str(adapter_dir)),
    ]


def test_mlx_block_unloads_and_refuses(settings: Settings, fake_mlx: dict, tmp_path: Path) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(png_bytes())
    predictor = infer.get_predictor("base", settings)
    predictor.predict(image, DEFAULT_CORD_SCHEMA)
    infer.training_started(16, settings)
    assert infer.resident_key() is None
    with pytest.raises(infer.InferenceBusyError):
        predictor.predict(image, DEFAULT_CORD_SCHEMA)  # a predictor obtained before the block is refused too


def test_mlx_missing_is_unavailable_with_install_hint(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    monkeypatch.setattr(infer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(infer.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(infer, "mlx_installed", lambda: False)
    with pytest.raises(infer.ModelUnavailableError, match="requirements-mlx.txt"):
        infer.get_predictor("base", settings)


# ---- GET /api/models ----


def _by_id(models: list[dict]) -> dict[str, dict]:
    return {m["id"]: m for m in models}


def test_models_lists_catalogue_and_claude_under_mocks(client: TestClient) -> None:
    models = _by_id(client.get("/api/models").json())
    assert {"qwen2-vl-2b-4bit", "qwen2.5-vl-3b-4bit", "qwen2.5-vl-3b-bf16", "claude"} <= set(models)
    assert models["claude"]["kind"] == "api" and models["claude"]["available"] is True
    assert models["qwen2-vl-2b-4bit"]["default_base"] is True
    assert all(m["available"] for m in models.values())


def test_models_claude_disabled_with_reason_without_env(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    claude = _by_id(client.get("/api/models").json())["claude"]
    assert claude["available"] is False
    assert "LLM_BASE_URL" in claude["reason"] and "LLM_API_KEY" in claude["reason"]

    settings.env.llm_base_url = "http://localhost:4000/v1"
    settings.env.llm_api_key = "sk-test"
    claude = _by_id(client.get("/api/models").json())["claude"]
    assert claude["available"] is True and claude["reason"] is None
    assert "sk-test" not in client.get("/api/models").text


def test_models_local_unavailable_reason_off_apple_silicon(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    monkeypatch.setattr(infer.platform, "machine", lambda: "x86_64")
    local = _by_id(client.get("/api/models").json())["qwen2-vl-2b-4bit"]
    assert local["available"] is False and "Apple Silicon" in local["reason"]


def test_finished_run_is_listed_as_run_id(client: TestClient, settings: Settings) -> None:
    conn = registry.connect(settings)
    conn.execute("INSERT INTO datasets VALUES ('d', 'd', '{}', 'x', NULL, 'upload')")
    conn.execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, metrics_json, created_at, finished_at) VALUES"
        " ('run1', 'd', 'qwen2-vl-2b-4bit', 'done', '{\"best_val_loss\": 0.4}', '2026-12-19', '2026-12-19'),"
        " ('run2', 'd', 'qwen2-vl-2b-4bit', 'running', NULL, '2026-12-19', NULL),"
        " ('run3', 'd', 'qwen2-vl-2b-4bit', 'failed', NULL, '2026-12-19', '2026-12-19')"
    )
    models = _by_id(client.get("/api/models").json())
    assert "run:run1" in models and "run:run2" not in models and "run:run3" not in models
    run = models["run:run1"]
    assert run["kind"] == "run" and run["base_model"] == "qwen2-vl-2b-4bit" and run["dataset_id"] == "d"
    assert run["metrics"] == {"best_val_loss": 0.4} and run["available"] is True
    assert "Qwen2-VL 2B" in run["label"]


def test_models_show_training_block(client: TestClient, settings: Settings) -> None:
    infer.training_started(16, settings)
    models = _by_id(client.get("/api/models").json())
    assert models["qwen2-vl-2b-4bit"]["available"] is False
    assert "Training in progress" in models["qwen2-vl-2b-4bit"]["reason"]
    assert models["claude"]["available"] is True


def test_huge_pdf_page_is_rendered_under_the_pixel_cap(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fitz

    settings.limits.max_pdf_page_pixels = 250_000
    fake = FixedPredictor('{"menu": [], "subtotal": null, "tax": null, "total": null}')
    monkeypatch.setattr(infer, "get_predictor", lambda *a, **k: fake)
    doc = fitz.open()
    doc.new_page(width=3000, height=3000)  # ~39 MP at 150 dpi without the cap
    blob = doc.tobytes()
    doc.close()
    res = _ocr(client, blob, "base", name="big.pdf")
    assert res.status_code == 200, res.text
    assert fake.size[0] * fake.size[1] <= 250_000
