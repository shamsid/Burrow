"""Embedding clients (M1-15).

The engine calls the local embedding server through the OpenAI-style
``/v1/embeddings`` route that llama.cpp's ``llama-server --embedding``
offers. The server listens on 127.0.0.1, so this never leaves the computer.
Until the model manager starts that server itself, its address comes from
``BURROW_EMBED_URL`` (and ``BURROW_EMBED_MODEL`` for the model id).
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from typing import Protocol
from urllib.parse import urlparse

import httpx

BATCH_SIZE = 32


class EmbeddingUnavailable(RuntimeError):
    """The embedding server isn't running or didn't answer."""


class Embedder(Protocol):
    model_id: str
    dimension: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HttpEmbedder:
    """Client for an OpenAI-compatible embeddings endpoint on this computer."""

    def __init__(
        self, base_url: str, model_id: str, api_key: str | None = None, timeout: float = 120.0
    ):
        host = urlparse(base_url).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            # Document text must never leave the machine through this client.
            raise ValueError("The embedding server must run on this computer")
        self.base_url = base_url.rstrip("/")
        self.model_id = model_id
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(timeout=timeout, headers=headers, trust_env=False)
        self.dimension = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            try:
                response = self._client.post(
                    f"{self.base_url}/v1/embeddings",
                    json={"model": self.model_id, "input": batch},
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise EmbeddingUnavailable(str(exc)) from exc
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            vectors.extend(_normalise(d["embedding"]) for d in data)
        if vectors:
            self.dimension = len(vectors[0])
        return vectors

    def probe(self) -> bool:
        """True when the server answers; also learns the vector size."""
        try:
            self.embed(["burrow"])
        except EmbeddingUnavailable:
            return False
        return True


class HashEmbedder:
    """A deterministic stand-in for tests: words hashed into a fixed-size vector."""

    def __init__(self, dimension: int = 64):
        self.model_id = f"test-hash-{dimension}"
        self.dimension = dimension

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dimension
            for word in re.findall(r"\w+", text.lower()):
                digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
                vec[int.from_bytes(digest, "big") % self.dimension] += 1.0
            out.append(_normalise(vec))
        return out


def _normalise(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def from_environment() -> Embedder | None:
    url = os.environ.get("BURROW_EMBED_URL")
    if not url:
        return None
    model = os.environ.get("BURROW_EMBED_MODEL", "qwen3-embedding-0.6b")
    return HttpEmbedder(url, model, os.environ.get("BURROW_EMBED_KEY"))
