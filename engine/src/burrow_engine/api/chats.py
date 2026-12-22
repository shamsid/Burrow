"""Chats (M1-08 to M1-11, M1-16): their store, and answers streamed as Server-Sent Events.

``GET /v1/chats?q=words`` searches every chat's questions, answers and title
(M1-17); see ``chat/history.py``.

``POST /v1/chats/{id}/messages`` answers with ``text/event-stream``. Each event
is ``event: <type>`` and ``data: <json>``, in this order:

- ``status``: ``{"state": "searching" | "starting_model"}``
- ``sources``: how many passages and files the answer reads, how many were
  left out because they didn't fit (M1-11), and notes such as
  ``whole_document_too_long`` (M1-09)
- ``token``: ``{"text": "..."}``, the answer as it's written
- ``done``: the saved message with its citations, and the chat (its new title)
- ``error``: ``{"code", "message"}`` when no answer could be written

A not-found answer (M1-10) goes straight to ``done`` without asking the model.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from burrow_engine.chat import ChatBusy, UnknownChat, UnknownPassage
from burrow_engine.chat.history import search_chats
from burrow_engine.search import Scope, UnknownScope
from burrow_engine.search.service import MAX_FILES_IN_SCOPE

router = APIRouter()


class ScopeIn(BaseModel):
    type: Literal["all", "collection", "files"] = "all"
    id: str | None = None
    ids: list[str] = Field(default_factory=list, max_length=MAX_FILES_IN_SCOPE)

    @model_validator(mode="after")
    def _complete(self) -> ScopeIn:
        if self.type == "collection" and not self.id:
            raise ValueError("Name the collection to search")
        if self.type == "files" and not self.ids:
            raise ValueError("Pick at least one file")
        return self

    def to_scope(self) -> Scope:
        if self.type == "collection":
            return Scope(collection_id=self.id)
        if self.type == "files":
            return Scope(file_ids=self.ids)
        return Scope()


class ChatIn(BaseModel):
    scope: ScopeIn = Field(default_factory=ScopeIn)
    whole_document: bool = False


class ChatPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    scope: ScopeIn | None = None
    whole_document: bool | None = None


class MessageIn(BaseModel):
    content: str = Field(max_length=8000)

    @field_validator("content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Type a question")
        return value


def _chats(request: Request):
    return request.app.state.chats


def _not_found(exc: Exception) -> HTTPException:
    if isinstance(exc, UnknownScope):
        return HTTPException(404, f"No such {exc.args[0]}")
    return HTTPException(404, "No such chat")


@router.get("/v1/chats")
def list_chats(request: Request, q: str | None = Query(default=None, max_length=500)) -> dict:
    """Every chat, newest first; with ``q``, the chats whose words match (M1-17)."""
    if q is not None and q.strip():
        return {"chats": search_chats(request.app.state.db, q), "query": q}
    return {"chats": _chats(request).list()}


@router.post("/v1/chats", status_code=201)
def create_chat(body: ChatIn, request: Request) -> dict:
    try:
        return _chats(request).create(body.scope.to_scope(), body.whole_document)
    except UnknownScope as exc:
        raise _not_found(exc) from exc


@router.get("/v1/chats/{chat_id}")
def get_chat(chat_id: str, request: Request) -> dict:
    try:
        return _chats(request).get(chat_id)
    except UnknownChat as exc:
        raise _not_found(exc) from exc


@router.patch("/v1/chats/{chat_id}")
def update_chat(chat_id: str, body: ChatPatch, request: Request) -> dict:
    try:
        return _chats(request).update(
            chat_id,
            title=body.title,
            scope=body.scope.to_scope() if body.scope else None,
            whole_document=body.whole_document,
        )
    except (UnknownChat, UnknownScope) as exc:
        raise _not_found(exc) from exc


@router.delete("/v1/chats/{chat_id}", status_code=204)
def delete_chat(chat_id: str, request: Request) -> None:
    try:
        _chats(request).delete(chat_id)
    except UnknownChat as exc:
        raise _not_found(exc) from exc


@router.post("/v1/chats/{chat_id}/messages")
def ask(chat_id: str, body: MessageIn, request: Request) -> StreamingResponse:
    try:
        events = _chats(request).ask(chat_id, body.content)
    except (UnknownChat, UnknownScope) as exc:
        raise _not_found(exc) from exc
    except ChatBusy as exc:
        raise HTTPException(409, "This chat is still answering. Stop it or wait.") from exc
    return StreamingResponse(
        _sse(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/v1/chats/{chat_id}/stop")
def stop(chat_id: str, request: Request) -> dict:
    return {"stopped": _chats(request).stop(chat_id)}


@router.get("/v1/passages/{passage_id}/context")
def passage_context(passage_id: str, request: Request) -> dict:
    """The cited passage on its page, for the source viewer (M1-08)."""
    try:
        return _chats(request).passage_context(passage_id)
    except UnknownPassage as exc:
        raise HTTPException(404, "This passage is gone. Its file may have been removed.") from exc


def _sse(events: Iterator[dict]) -> Iterator[str]:
    try:
        for event in events:
            kind = event.pop("type")
            yield f"event: {kind}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
    finally:
        close = getattr(events, "close", None)
        if close:
            close()  # the screen went away: save what was written
