"""Hardware probe and memory-tier choice (FR-40).

Reads the chip name and memory with `sysctl` on macOS (`machdep.cpu.brand_string`, `hw.memsize`), checks for
Apple Silicon (`platform.machine()`, or `hw.optional.arm64` when Python runs under Rosetta) and picks the
config tier whose [min_gb, max_gb) range holds the memory size.
"""

from __future__ import annotations

import os
import platform
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import lru_cache

from app.core.config import Settings, Tier

Sysctl = Callable[[str], str | None]

NOT_APPLE_SILICON = (
    "Training needs an Apple Silicon Mac (MLX on Metal); this machine is {chip}. "
    "OCR with Claude and evaluation still work."
)


@dataclass(frozen=True)
class HardwareInfo:
    """What the probe found."""

    chip: str
    memory_gb: float
    apple_silicon: bool
    metal: bool
    system: str
    machine: str

    def to_dict(self) -> dict[str, object]:
        """Plain dict view."""
        return asdict(self)


def run_sysctl(name: str) -> str | None:
    """`sysctl -n <name>`, or None when unavailable."""
    try:
        out = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _physical_memory_bytes() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return 0


def probe(
    sysctl: Sysctl = run_sysctl,
    system: str | None = None,
    machine: str | None = None,
) -> HardwareInfo:
    """Probe this machine. Arguments exist so tests can simulate any chip and memory size."""
    system = system or platform.system()
    machine = machine or platform.machine()
    if system == "Darwin":
        chip = sysctl("machdep.cpu.brand_string") or "Unknown Mac"
        memsize = sysctl("hw.memsize")
        memory_bytes = int(memsize) if memsize and memsize.isdigit() else _physical_memory_bytes()
        apple_silicon = machine == "arm64" or sysctl("hw.optional.arm64") == "1"
    else:
        chip = platform.processor() or machine or "Unknown CPU"
        memory_bytes = _physical_memory_bytes()
        apple_silicon = False
    return HardwareInfo(
        chip=chip,
        memory_gb=round(memory_bytes / 1024**3, 1),
        apple_silicon=apple_silicon,
        metal=apple_silicon,  # every Apple Silicon Mac has a Metal GPU; Intel Macs are not supported by MLX
        system=system,
        machine=machine,
    )


@lru_cache(maxsize=1)
def get_hardware() -> HardwareInfo:
    """Probe once per process."""
    return probe()


def pick_tier(memory_gb: float, tiers: list[Tier]) -> Tier:
    """The tier with min_gb <= memory < max_gb (no max means unbounded); the smallest tier if none match."""
    for tier in sorted(tiers, key=lambda t: t.min_gb, reverse=True):
        if memory_gb >= tier.min_gb and (tier.max_gb is None or memory_gb < tier.max_gb):
            return tier
    return min(tiers, key=lambda t: t.min_gb)


def training_block_reason(hw: HardwareInfo) -> str | None:
    """Why local training is impossible on this machine, or None."""
    return None if hw.apple_silicon else NOT_APPLE_SILICON.format(chip=hw.chip)


def selected_tier(settings: Settings, hw: HardwareInfo | None = None) -> Tier:
    """Tier for this machine from config."""
    return pick_tier((hw or get_hardware()).memory_gb, settings.tiers)
