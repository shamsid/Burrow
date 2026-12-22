"""Content fingerprints (M1-02): BLAKE3 of the file's bytes, read in pieces."""

from __future__ import annotations

from pathlib import Path

from blake3 import blake3

PIECE = 1 << 20


def file_hash(path: Path) -> str:
    hasher = blake3()
    with path.open("rb") as handle:
        while piece := handle.read(PIECE):
            hasher.update(piece)
    return hasher.hexdigest()
