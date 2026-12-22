"""Reranking client (M1-15) for llama.cpp's ``llama-server --rerank``.

``POST /v1/rerank`` takes a query and passages and returns a relevance score
per passage. The server listens on 127.0.0.1, so text never leaves the computer.
"""

from __future__ import annotations

from urllib.parse import urlparse

import httpx


class RerankUnavailable(RuntimeError):
    """The reranking server isn't running or didn't answer."""


class HttpReranker:
    def __init__(
        self, base_url: str, model_id: str, api_key: str | None = None, timeout: float = 60.0
    ):
        if urlparse(base_url).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("The reranking server must run on this computer")
        self.base_url = base_url.rstrip("/")
        self.model_id = model_id
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(timeout=timeout, headers=headers, trust_env=False)

    def rerank(
        self, query: str, passages: list[str], top_n: int | None = None
    ) -> list[tuple[int, float]]:
        """(passage index, score) pairs, best first."""
        if not passages:
            return []
        body: dict = {"model": self.model_id, "query": query, "documents": passages}
        if top_n:
            body["top_n"] = top_n
        try:
            response = self._client.post(f"{self.base_url}/v1/rerank", json=body)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RerankUnavailable(str(exc)) from exc
        results = [(r["index"], float(r["relevance_score"])) for r in response.json()["results"]]
        results.sort(key=lambda pair: pair[1], reverse=True)
        return results[:top_n] if top_n else results
