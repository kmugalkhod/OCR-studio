"""Typed settings loaded from config.yaml (path overridable with OCR_STUDIO_CONFIG) and .env."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = REPO_ROOT / "config.yaml"
TRUTHY = {"1", "true", "yes", "on"}


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    # The Vite dev server's origin. Allowed past the origin check only in dev mode (OCR_STUDIO_DEV=1, set by
    # `make dev`); otherwise it is None and only the app's own origin may send state-changing requests.
    dev_origin: str | None = None


class PathsConfig(BaseModel):
    data_root: Path
    datasets: Path
    runs: Path
    reports: Path
    registry: Path
    cord_local: Path
    cord_hf_repo: str


class LimitsConfig(BaseModel):
    max_upload_mb: int
    max_zip_members: int
    max_uncompressed_mb: int
    max_pdf_pages: int  # per PDF file
    pdf_dpi: int
    max_pdf_pages_per_import: int = 500  # across every PDF in one dataset import
    max_pdf_page_pixels: int = 16_000_000  # a larger page is rendered at a lower dpi to stay under this


class ModelEntry(BaseModel):
    id: str
    label: str
    kind: Literal["local", "api"]
    hf_repo: str | None = None
    quantisation: str | None = None


class Tier(BaseModel):
    min_gb: float
    max_gb: float | None = None
    base_model: str
    method: str
    batch_size: int
    grad_accum: int
    max_pixels: int
    grad_checkpointing: bool
    lr: float
    lora_r: int
    lora_alpha: int
    epochs: int
    warning: str | None = None


class TrainingConfig(BaseModel):
    backend: str = "mlx"
    cancel_grace_s: float = 10
    metrics_flush_every: int = 10


class InferenceConfig(BaseModel):
    local_during_training_min_gb: float = 48
    max_new_tokens: int = 1024
    temperature: float = 0.0


class PricesConfig(BaseModel):
    mac_usd_per_hour: float
    claude_usd_per_m_input: float
    claude_usd_per_m_output: float
    est_tokens_per_image_in: int
    est_tokens_per_image_out: int


class AutolabelConfig(BaseModel):
    concurrency: int = 4
    max_retries: int = 3
    backoff_base_s: float = 1.0
    schema_suggest_samples: int = 5
    est_seconds_per_call: float = 6.0


class GatesConfig(BaseModel):
    valid_json_min: float = 0.95


class EvalConfig(BaseModel):
    max_models: int = 3
    worst_samples: int = 5
    gates: GatesConfig = Field(default_factory=GatesConfig)


class JobsConfig(BaseModel):
    event_log_max: int = 5000
    sse_ping_s: float = 15


class MockConfig(BaseModel):
    step_delay_ms: int = 50
    steps: int = 20


class BaselineConfig(BaseModel):
    model: str | None = None  # default Claude model id; env BASELINE_MODEL overrides it


class EnvSettings(BaseModel):
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    baseline_model: str | None = None  # None: Claude is shown as unavailable with the reason


class Settings(BaseModel):
    seed: int = 42
    server: ServerConfig = Field(default_factory=ServerConfig)
    paths: PathsConfig
    limits: LimitsConfig
    models: list[ModelEntry]
    tiers: list[Tier]
    training: TrainingConfig = Field(default_factory=TrainingConfig)
    inference: InferenceConfig = Field(default_factory=InferenceConfig)
    prices: PricesConfig
    autolabel: AutolabelConfig = Field(default_factory=AutolabelConfig)
    eval: EvalConfig = Field(default_factory=EvalConfig)
    jobs: JobsConfig = Field(default_factory=JobsConfig)
    mock: MockConfig = Field(default_factory=MockConfig)
    baseline: BaselineConfig = Field(default_factory=BaselineConfig)
    env: EnvSettings
    config_path: Path

    def model_by_id(self, model_id: str) -> ModelEntry | None:
        """Return the catalogue entry with this id, or None."""
        return next((m for m in self.models if m.id == model_id), None)


def config_path() -> Path:
    """Path of config.yaml: OCR_STUDIO_CONFIG when set, else the repo root copy."""
    override = os.environ.get("OCR_STUDIO_CONFIG")
    return Path(override).expanduser().resolve() if override else DEFAULT_CONFIG


def _resolve_paths(raw: dict, base: Path) -> None:
    paths = raw.get("paths") or {}
    for key, value in paths.items():
        if key == "cord_hf_repo" or value is None:
            continue
        p = Path(value).expanduser()
        paths[key] = p if p.is_absolute() else (base / p).resolve()


def load_settings(path: Path | None = None) -> Settings:
    """Read config.yaml and .env into typed settings.

    Relative paths resolve against the folder that holds the config file.
    """
    path = path or config_path()
    load_dotenv(path.parent / ".env", override=False)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    _resolve_paths(raw, path.parent)
    if not dev_mode():
        (raw.get("server") or {}).pop("dev_origin", None)
    baseline = BaselineConfig.model_validate(raw.get("baseline") or {})
    raw["env"] = EnvSettings(
        llm_base_url=os.environ.get("LLM_BASE_URL") or None,
        llm_api_key=os.environ.get("LLM_API_KEY") or None,
        baseline_model=os.environ.get("BASELINE_MODEL") or baseline.model,
    )
    raw["config_path"] = path
    return Settings.model_validate(raw)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide cached settings."""
    return load_settings()


def reset_settings() -> None:
    """Forget cached settings (tests call this after changing OCR_STUDIO_CONFIG)."""
    get_settings.cache_clear()


def dev_mode() -> bool:
    """True when OCR_STUDIO_DEV=1 (`make dev`): the Vite dev server origin passes the origin check."""
    return os.environ.get("OCR_STUDIO_DEV", "0").strip().lower() in TRUTHY


def mock_mode() -> bool:
    """True when MOCK_MODELS=1: local VLM, Claude client and trainer are replaced by deterministic fakes."""
    get_settings()  # ensures .env has been loaded
    return os.environ.get("MOCK_MODELS", "0").strip().lower() in TRUTHY
