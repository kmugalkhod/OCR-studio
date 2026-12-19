from __future__ import annotations

import json
import logging
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from PIL import Image

from app.core import infer, registry
from app.core.baseline import ClaudeClient, claude_status, cost_usd, get_claude_client
from app.core.config import Settings
from app.core.infer import (
    InferenceBusyError,
    ModelUnavailableError,
    UnknownModelError,
    get_predictor,
    resolve_model,
)
from app.core.mocks import MockClaude, MockPredictor, find_gold
from app.core.prompting import parse_json_output

SCHEMA = {"menu": [{"nm": "text", "price": "number"}], "total": {"total_price": "text"}}
GOLD = {
    "menu": [{"nm": f"Item {i}", "price": f"{i}.50"} for i in range(1, 9)],
    "total": {"total_price": "36.00"},
}


def _png(path: Path, color: tuple[int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), color).save(path)
    return path


@pytest.fixture
def known_image(settings: Settings) -> Path:
    """An image stored in a dataset folder with a labelled registry row."""
    image = _png(Path(settings.paths.datasets) / "d1" / "images" / "r1.png", (10, 20, 30))
    conn = registry.connect(settings)
    conn.execute(
        "INSERT INTO datasets VALUES ('d1', 'demo', ?, '2026-12-19', NULL, 'import')", (json.dumps(SCHEMA),)
    )
    conn.execute(
        "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, source)"
        " VALUES ('r1', 'd1', 'images/r1.png', 'test', ?, 'labeled', 'import')",
        (json.dumps(GOLD),),
    )
    return image


@pytest.fixture
def finished_run(settings: Settings, known_image: Path) -> str:
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES ('run1', 'd1', 'qwen2-vl-2b-4bit', 'done', '2026-12-19')"
    )
    return "run:run1"


@pytest.fixture(autouse=True)
def _unblock() -> None:
    infer.set_local_block(None)
    yield
    infer.set_local_block(None)


# ---- resolver ----


def test_resolves_catalogue_claude_base_and_run(settings: Settings, finished_run: str) -> None:
    local = resolve_model("qwen2-vl-2b-4bit", settings)
    assert local.kind == "local" and local.hf_repo == "mlx-community/Qwen2-VL-2B-Instruct-4bit"
    assert resolve_model("claude", settings).kind == "api"
    assert resolve_model("base", settings).base_model == "qwen2-vl-2b-4bit"  # smallest tier by default
    assert resolve_model("base", settings, base_model="qwen2.5-vl-3b-4bit").base_model == "qwen2.5-vl-3b-4bit"
    run = resolve_model(finished_run, settings)
    assert run.kind == "run" and run.is_local
    assert run.adapter_path == Path(settings.paths.runs) / "run1" / "adapters.safetensors"


@pytest.mark.parametrize("model_id", ["", "gpt-4o", "run:", "run:missing", "run:../etc", "run:a b", "BASE"])
def test_resolver_rejects_unknown_ids(settings: Settings, model_id: str) -> None:
    with pytest.raises(UnknownModelError):
        resolve_model(model_id, settings)


def test_resolver_rejects_unfinished_run(settings: Settings, known_image: Path) -> None:
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES ('r2', 'd1', 'qwen2-vl-2b-4bit', 'running', '2026-12-19')"
    )
    with pytest.raises(UnknownModelError):
        resolve_model("run:r2", settings)


def test_get_predictor_rejects_unknown_id(settings: Settings) -> None:
    with pytest.raises(UnknownModelError):
        get_predictor("nope", settings)


# ---- mocks ----


def test_mock_gold_lookup_by_content_hash(settings: Settings, known_image: Path, tmp_path: Path) -> None:
    copy = tmp_path / "upload" / "same.png"
    copy.parent.mkdir()
    shutil.copy(known_image, copy)
    assert find_gold(known_image, settings) == GOLD
    assert find_gold(copy, settings) == GOLD  # same bytes, different path
    assert find_gold(_png(tmp_path / "other.png", (1, 2, 3)), settings) is None


def test_mock_models_differ_but_are_deterministic(
    settings: Settings, known_image: Path, finished_run: str
) -> None:
    outputs = {}
    for model_id in ("base", "qwen2.5-vl-3b-4bit", "claude", finished_run):
        predictor = get_predictor(model_id, settings)
        first = predictor.predict(known_image, SCHEMA)
        second = get_predictor(model_id, settings).predict(known_image, SCHEMA)
        assert first == second
        outputs[model_id] = first.text
    assert len(set(outputs.values())) == len(outputs)


def test_mock_error_rate_orders_run_claude_base(
    settings: Settings, known_image: Path, finished_run: str
) -> None:
    def errors(model_id: str) -> int:
        total = 0
        for i in range(30):
            image = _png(Path(settings.paths.datasets) / "d1" / "images" / f"e{i}.png", (i, 2 * i, 3 * i))
            registry.connect(settings).execute(
                "INSERT OR IGNORE INTO rows (id, dataset_id, image_path, split, fields_json, status, source)"
                " VALUES (?, 'd1', ?, 'test', ?, 'labeled', 'import')",
                (f"e{i}", f"images/e{i}.png", json.dumps(GOLD)),
            )
            parsed = parse_json_output(MockPredictor(model_id, settings).predict(image, SCHEMA).text)
            got = parsed.fields or {}
            total += sum(a != b for a, b in zip(got.get("menu", []), GOLD["menu"], strict=False))
            total += got.get("total") != GOLD["total"]
        return total

    assert errors(finished_run) < errors("claude") < errors("qwen2-vl-2b-4bit")


def test_mock_unknown_image_returns_schema_shaped_json(settings: Settings, tmp_path: Path) -> None:
    image = _png(tmp_path / "new.png", (200, 100, 50))
    pred = get_predictor("claude", settings).predict(image, SCHEMA)
    fields = parse_json_output(pred.text).fields
    assert fields is not None and set(fields) == {"menu", "total"}
    assert pred.latency_ms > 0 and pred.tokens_out > 0


def test_mock_claude_double_pass_disagrees_deterministically(settings: Settings, known_image: Path) -> None:
    claude = MockClaude(settings)
    cold = claude.label(known_image, SCHEMA, temperature=0.0)
    warm = claude.label(known_image, SCHEMA, temperature=0.7)
    assert cold.text == claude.ocr(known_image, SCHEMA).text
    assert parse_json_output(warm.text).fields != parse_json_output(cold.text).fields
    assert warm == claude.label(known_image, SCHEMA, temperature=0.7)


def test_mock_claude_suggests_schema_from_gold(settings: Settings, known_image: Path, tmp_path: Path) -> None:
    suggested = parse_json_output(MockClaude(settings).suggest_schema([known_image]).text).fields
    assert suggested == {"menu": [{"nm": "text", "price": "text"}], "total": {"total_price": "text"}}
    fallback = parse_json_output(
        MockClaude(settings).suggest_schema([_png(tmp_path / "u.png", (9, 9, 9))]).text
    )
    assert fallback.ok and "menu" in fallback.fields


def test_no_mlx_import(settings: Settings, known_image: Path) -> None:
    get_predictor("base", settings).predict(known_image, SCHEMA)
    assert not any(name == "mlx" or name.startswith(("mlx.", "mlx_vlm")) for name in sys.modules)


# ---- local inference guard (ADR-0008) ----


def test_local_block_refuses_local_models_but_not_claude(settings: Settings, known_image: Path) -> None:
    infer.set_local_block("Training in progress")
    with pytest.raises(InferenceBusyError, match="Training in progress"):
        get_predictor("base", settings)
    assert get_predictor("claude", settings).predict(known_image, SCHEMA).text
    assert infer.resident_key() is None


def test_real_mode_local_model_off_apple_silicon(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    monkeypatch.setattr(infer.platform, "machine", lambda: "x86_64")
    with pytest.raises(ModelUnavailableError, match="Apple Silicon"):
        get_predictor("base", settings)


# ---- Claude client ----

SECRET = "sk-test-very-secret-key"


def _status_error(cls: type[openai.APIStatusError], code: int) -> openai.APIStatusError:
    response = httpx.Response(code, request=httpx.Request("POST", "http://proxy/v1/chat/completions"))
    return cls(f"status {code}", response=response, body=None)


class FakeCompletions:
    def __init__(self, failures: list[Exception]) -> None:
        self.failures = failures
        self.calls: list[dict] = []

    def create(self, **kwargs: object) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        message = SimpleNamespace(content='{"total": {"total_price": "1"}}')
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)],
            usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=50),
        )


def _client(
    settings: Settings, failures: list[Exception]
) -> tuple[ClaudeClient, FakeCompletions, list[float]]:
    settings.env.llm_base_url = "http://proxy/v1"
    settings.env.llm_api_key = SECRET
    completions = FakeCompletions(failures)
    sleeps: list[float] = []
    fake = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return ClaudeClient(settings, client=fake, sleep=sleeps.append), completions, sleeps


def test_claude_retries_429_and_5xx_with_backoff(
    settings: Settings, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    image = _png(tmp_path / "a.png", (1, 1, 1))
    failures = [_status_error(openai.RateLimitError, 429), _status_error(openai.InternalServerError, 503)]
    client, completions, sleeps = _client(settings, failures)
    with caplog.at_level(logging.DEBUG):
        pred = client.ocr(image, SCHEMA)
    assert parse_json_output(pred.text).ok
    assert (pred.tokens_in, pred.tokens_out) == (1000, 50)
    assert len(completions.calls) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]
    content = completions.calls[0]["messages"][0]["content"]
    assert content[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert SECRET not in caplog.text and SECRET not in repr(client)


def test_claude_gives_up_after_max_retries(settings: Settings, tmp_path: Path) -> None:
    image = _png(tmp_path / "a.png", (1, 1, 1))
    failures = [_status_error(openai.RateLimitError, 429) for _ in range(10)]
    client, completions, _ = _client(settings, failures)
    with pytest.raises(openai.RateLimitError):
        client.ocr(image, SCHEMA)
    assert len(completions.calls) == settings.autolabel.max_retries + 1


def test_claude_does_not_retry_client_errors(settings: Settings, tmp_path: Path) -> None:
    image = _png(tmp_path / "a.png", (1, 1, 1))
    client, completions, sleeps = _client(settings, [_status_error(openai.BadRequestError, 400)])
    with pytest.raises(openai.BadRequestError):
        client.ocr(image, SCHEMA)
    assert len(completions.calls) == 1 and sleeps == []


def test_claude_unconfigured_is_unavailable_with_reason(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    available, reason = claude_status(settings)
    assert not available and "LLM_BASE_URL" in reason and "LLM_API_KEY" in reason
    with pytest.raises(ModelUnavailableError):
        get_claude_client(settings)


def test_mock_mode_uses_mock_claude(settings: Settings) -> None:
    assert isinstance(get_claude_client(settings), MockClaude)
    assert claude_status(settings) == (True, None)


def test_cost_from_config_prices(settings: Settings) -> None:
    assert cost_usd(settings.prices, 1_000_000, 1_000_000) == pytest.approx(18.0)
