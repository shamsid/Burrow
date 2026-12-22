"""``POST /v1/search``: the passages that answer a question (M1-05 to M1-07, M1-10).

The chat route (M1-16) builds its prompt from the same search; this route lets
the screens see the passages on their own.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from burrow_engine.search import Scope, UnknownScope
from burrow_engine.search.service import MAX_FILES_IN_SCOPE, RESULTS

router = APIRouter()


class SearchIn(BaseModel):
    query: str = Field(max_length=2000)
    collection_id: str | None = None
    file_ids: list[str] = Field(default_factory=list, max_length=MAX_FILES_IN_SCOPE)
    limit: int = Field(default=RESULTS, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Type something to search for")
        return value

    @model_validator(mode="after")
    def _one_scope(self) -> SearchIn:
        if self.collection_id and self.file_ids:
            raise ValueError("Search a collection or picked files, not both")
        return self


@router.post("/v1/search")
def search(body: SearchIn, request: Request) -> dict:
    scope = Scope(collection_id=body.collection_id, file_ids=body.file_ids)
    try:
        result = request.app.state.search.search(body.query, scope, limit=body.limit)
    except UnknownScope as exc:
        raise HTTPException(404, f"No such {exc.args[0]}") from exc
    return result.as_dict()
