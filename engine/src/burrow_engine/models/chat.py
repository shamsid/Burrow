"""Chat model client (M1-14, M1-16).

The engine talks to the local chat server through the OpenAI-style
``/v1/chat/completions`` route, which both ``llama-server`` and
``mlx_lm.server`` offer, with ``stream: true`` so words reach the screen as
they are written. The server listens on 127.0.0.1, so the question and the
passages never leave the computer.

Token counts (M1-11) come from llama.cpp's ``/tokenize`` route when the server
has one; otherwise from an estimate that errs on the high side, so a prompt is
never cut without a warning.
"""

from __future__ import annotations

import json
import math
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

import httpx

from burrow_engine.ingest.chunker import count_tokens as count_words

# Words and symbols to tokens: Qwen's tokenizer averages about 1.3 tokens per
# word in English; 1.5 leaves room for other languages and codes.
ESTIMATE_FACTOR = 1.5


class ChatUnavailable(RuntimeError):
    """The chat server isn't running or stopped answering. The message says why."""


THOUGHT_ONLY = "the model used its whole answer length thinking and wrote no answer"


def log_tail(path: Path | None, lines: int = 3) -> str:
    """The last lines of a server's log, to show where it stopped and why."""
    if path is None:
        return ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            last = deque((ln.strip() for ln in fh if ln.strip()), maxlen=lines)
    except OSError:
        return ""
    return " / ".join(last)[-300:]


def _error_text(body: bytes) -> str:
    """The reason in a server's error answer: OpenAI-style JSON, or the start of the text."""
    try:
        data = json.loads(body)
    except ValueError:
        return body.decode("utf-8", "replace").strip()[:200]
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)[:200]
    if error:
        return str(error)[:200]
    return json.dumps(data)[:200]


class ChatModel(Protocol):
    model_id: str
    context_length: int

    def stream(self, messages: list[dict], max_tokens: int) -> Iterator[str]: ...

    def count_tokens(self, text: str) -> int: ...


def estimate_tokens(text: str) -> int:
    return math.ceil(count_words(text) * ESTIMATE_FACTOR) + 4


class HttpChatModel:
    """Client for an OpenAI-compatible chat server on this computer."""

    def __init__(
        self,
        base_url: str,
        model_id: str,
        context_length: int,
        api_key: str | None = None,
        timeout: float = 600.0,
        on_use=None,
        log_path: Path | None = None,
        request_model: str | None = None,
    ):
        if urlparse(base_url).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("The chat server must run on this computer")
        self.base_url = base_url.rstrip("/")
        self.model_id = model_id
        # The name sent as "model". mlx_lm.server reads it as a model to load and
        # looks it up on Hugging Face, so it gets "default_model": the one it started with.
        self.request_model = request_model or model_id
        self.context_length = context_length
        self._on_use = on_use or (lambda: None)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        timeout_cfg = httpx.Timeout(timeout, connect=10.0)
        self._client = httpx.Client(timeout=timeout_cfg, headers=headers, trust_env=False)
        self._can_tokenize = True
        self.log_path = log_path

    def _stopped(self, what: str) -> ChatUnavailable:
        """What happened, with where the server's log is and how it ends."""
        if self.log_path is None:
            return ChatUnavailable(f"{what}.")
        tail = log_tail(self.log_path)
        ending = f", which ends: {tail}" if tail else ""
        return ChatUnavailable(f"{what}. Its log is {self.log_path}{ending}")

    def stream(self, messages: list[dict], max_tokens: int) -> Iterator[str]:
        """The answer's text, piece by piece.

        Raises ChatUnavailable with the reason when the server answers with an
        error, stops mid-answer, or spends the whole answer length thinking.
        """
        body = {
            "model": self.request_model,
            "messages": messages,
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            # Answers come from the passages, so a thinking model needn't think
            # first; its thoughts would use up max_tokens before any answer.
            # llama-server and mlx_lm.server both pass this to the chat template.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        wrote, thought, finished = False, False, False
        try:
            with self._client.stream(
                "POST", f"{self.base_url}/v1/chat/completions", json=body
            ) as response:
                if response.status_code >= 400:
                    reason = _error_text(response.read())
                    raise ChatUnavailable(
                        f"The chat server answered {response.status_code}"
                        + (f": {reason}" if reason else ".")
                    )
                for line in response.iter_lines():
                    self._on_use()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        reason = _error_text(json.dumps({"error": chunk["error"]}).encode())
                        raise ChatUnavailable(f"The chat server reported an error: {reason}")
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            wrote = True
                            yield piece
                        if delta.get("reasoning_content") or delta.get("reasoning"):
                            thought = True
                        if choice.get("finish_reason"):
                            finished = True
        except httpx.HTTPError as exc:
            raise self._stopped(f"The chat server stopped answering ({exc})") from exc
        if not finished:
            raise self._stopped("The chat server stopped in the middle of the answer")
        if thought and not wrote:
            raise ChatUnavailable(THOUGHT_ONLY[0].upper() + THOUGHT_ONLY[1:] + ".")

    def count_tokens(self, text: str) -> int:
        if self._can_tokenize:
            try:
                response = self._client.post(
                    f"{self.base_url}/tokenize", json={"content": text}, timeout=30.0
                )
                if response.status_code == 404:
                    self._can_tokenize = False  # mlx_lm.server has no tokenizer route
                else:
                    response.raise_for_status()
                    return len(response.json()["tokens"])
            except (httpx.HTTPError, KeyError, ValueError):
                self._can_tokenize = False
        return estimate_tokens(text)
