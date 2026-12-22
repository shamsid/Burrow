"""The model catalogue shipped with the engine, graded for this computer (M1-12, M1-13).

Each model lists its files per format: ``gguf`` for llama.cpp everywhere, and
``mlx`` for chat models on Apple silicon. The engine picks one format per
computer; sizes, memory estimates and fit labels follow that format.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from burrow_engine.hardware import fit_label

# Until each model has a measured figure, estimate the memory a model needs
# as its file size plus a fifth, plus 1 GB for the context and runtime.
OVERHEAD_SHARE = 0.2
OVERHEAD_MB = 1024

HF_BASE = "https://huggingface.co"


@lru_cache(maxsize=1)
def load() -> list[dict]:
    text = (resources.files("burrow_engine") / "catalogue.json").read_text(encoding="utf-8")
    return json.loads(text)["models"]


def get(model_id: str) -> dict | None:
    return next((m for m in load() if m["id"] == model_id), None)


def format_for(model: dict, mlx_available: bool) -> str:
    """MLX for chat models when this Mac can run it, otherwise GGUF for llama.cpp."""
    if mlx_available and model["role"] == "chat" and "mlx" in model.get("formats", {}):
        return "mlx"
    return "gguf"


def files_for(model: dict, fmt: str) -> list[dict]:
    """The files to download, each with its address on Hugging Face."""
    spec = model["formats"][fmt]
    base = f"{HF_BASE}/{spec['repo']}/resolve/{spec['revision']}"
    return [{**f, "url": f"{base}/{f['name']}"} for f in spec["files"]]


def download_size(model: dict, fmt: str) -> int:
    return sum(f["size"] for f in model["formats"][fmt]["files"])


def memory_needed_mb(model: dict, fmt: str = "gguf") -> int | None:
    if model.get("memory_needed_mb"):
        return int(model["memory_needed_mb"])
    size = download_size(model, fmt) if model.get("formats") else model.get("size_bytes")
    if not size:
        return None
    size_mb = size / (1024 * 1024)
    return int(size_mb * (1 + OVERHEAD_SHARE) + OVERHEAD_MB)


def graded(memory_mb: int, mlx_available: bool = False) -> list[dict]:
    """Every model with its format, download size and fit label for this computer."""
    out = []
    for model in load():
        fmt = format_for(model, mlx_available)
        needed = memory_needed_mb(model, fmt)
        public = {k: v for k, v in model.items() if k != "formats"}
        out.append(
            {
                **public,
                "built_in": bool(model.get("built_in")),
                "format": fmt,
                "size_bytes": download_size(model, fmt),
                "memory_needed_mb": needed,
                "fit_label": fit_label(needed, memory_mb),
            }
        )
    return out


def recommended_chat_model(memory_mb: int, mlx_available: bool = False) -> str | None:
    """The largest chat model that runs well here (Qwen 3.5 9B on 16 GB, else 4B)."""
    fits = [
        m
        for m in graded(memory_mb, mlx_available)
        if m["role"] == "chat" and m["fit_label"] == "runs_well"
    ]
    if not fits:
        return None
    return max(fits, key=lambda m: m["size_bytes"])["id"]
