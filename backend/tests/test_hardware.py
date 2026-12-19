from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.hardware import HardwareInfo, pick_tier, probe, selected_tier, training_block_reason

GB = 1024**3


def _mac(memory_gb: int, chip: str = "Apple M4", arm64: str | None = "1"):
    values = {"machdep.cpu.brand_string": chip, "hw.memsize": str(memory_gb * GB), "hw.optional.arm64": arm64}
    return values.get


@pytest.mark.parametrize(
    ("memory_gb", "base_model", "method", "warning"),
    [
        (15, "qwen2-vl-2b-4bit", "qlora", True),
        (16, "qwen2-vl-2b-4bit", "qlora", False),
        (24, "qwen2.5-vl-3b-4bit", "qlora", False),
        (48, "qwen2.5-vl-3b-bf16", "lora", False),
        (128, "qwen2.5-vl-3b-bf16", "lora", False),
    ],
)
def test_ac10_tier_at_each_boundary(
    settings: Settings, memory_gb: int, base_model: str, method: str, warning: bool
) -> None:
    hw = probe(sysctl=_mac(memory_gb), system="Darwin", machine="arm64")
    assert hw.memory_gb == memory_gb and hw.apple_silicon and hw.metal and hw.chip == "Apple M4"
    tier = selected_tier(settings, hw)
    assert (tier.base_model, tier.method, bool(tier.warning)) == (base_model, method, warning)
    assert training_block_reason(hw) is None


def test_16gb_tier_is_small_batch_with_checkpointing(settings: Settings) -> None:
    tier = pick_tier(16, settings.tiers)
    assert tier.batch_size == 1 and tier.grad_checkpointing
    assert tier.max_pixels < pick_tier(24, settings.tiers).max_pixels


def test_ac10_intel_mac_disables_training(settings: Settings) -> None:
    hw = probe(
        sysctl=_mac(32, chip="Intel(R) Core(TM) i9-9980HK", arm64=None), system="Darwin", machine="x86_64"
    )
    assert not hw.apple_silicon and not hw.metal
    reason = training_block_reason(hw)
    assert reason and "Apple Silicon" in reason and "Intel" in reason and "Claude" in reason


def test_rosetta_python_on_apple_silicon_counts_as_apple_silicon() -> None:
    hw = probe(sysctl=_mac(16), system="Darwin", machine="x86_64")
    assert hw.apple_silicon


def test_linux_is_not_apple_silicon() -> None:
    hw = probe(sysctl=lambda name: None, system="Linux", machine="x86_64")
    assert not hw.apple_silicon and hw.memory_gb >= 0
    assert training_block_reason(hw)


def test_missing_sysctl_values_fall_back() -> None:
    hw = probe(sysctl=lambda name: None, system="Darwin", machine="arm64")
    assert hw.chip == "Unknown Mac" and hw.apple_silicon


def test_info_dict() -> None:
    info = HardwareInfo("Apple M4", 16.0, True, True, "Darwin", "arm64").to_dict()
    assert info["memory_gb"] == 16.0
