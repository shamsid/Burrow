"""Hardware check for the Models and first-run screens (M1-13)."""

from __future__ import annotations

import platform
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

import psutil

# Starting thresholds: a model "runs well" when it needs at most 60% of memory,
# "runs slowly" up to 90%, and is "too large" beyond that. Tune with the eval set.
RUNS_WELL_SHARE = 0.60
RUNS_SLOWLY_SHARE = 0.90


@dataclass(frozen=True)
class Hardware:
    memory_mb: int
    chip: str
    free_disk_mb: int
    os: str
    arch: str
    engine: str  # "mlx" on Apple silicon, otherwise "llama.cpp"


def is_apple_silicon() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def chip_name() -> str:
    if platform.system() == "Darwin":
        try:
            import subprocess

            out = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True, text=True, timeout=2, check=False,
            )
            if out.stdout.strip():
                return out.stdout.strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def detect(data_dir: Path) -> Hardware:
    probe = data_dir if data_dir.exists() else Path.home()
    return Hardware(
        memory_mb=psutil.virtual_memory().total // (1024 * 1024),
        chip=chip_name(),
        free_disk_mb=shutil.disk_usage(probe).free // (1024 * 1024),
        os=platform.system(),
        arch=platform.machine(),
        engine="mlx" if is_apple_silicon() else "llama.cpp",
    )


def fit_label(memory_needed_mb: int | None, memory_mb: int) -> str | None:
    if not memory_needed_mb or memory_mb <= 0:
        return None
    share = memory_needed_mb / memory_mb
    if share <= RUNS_WELL_SHARE:
        return "runs_well"
    if share <= RUNS_SLOWLY_SHARE:
        return "runs_slowly"
    return "too_large"


def as_dict(hw: Hardware) -> dict:
    return asdict(hw)
