"""HTTP routes for milestone 1's first screens: health, system, collections
and settings. Import routes are in ``imports.py`` and model routes in
``models.py``, search in ``search.py``, chats in ``chats.py``."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from burrow_engine import __version__, catalogue, hardware
from burrow_engine.ids import now_ms, uuid7
from burrow_engine.models.servers import mlx_available

router = APIRouter()

# Settings the screens may change, with their defaults (offline mode is on).
SETTING_DEFAULTS: dict[str, Any] = {
    "offline_mode": True,
    "share_usage_data": False,
    "ocr": True,
    "new_chat_scope": "all",
    "theme": "system",
    "chat_model_id": None,
}
SETTING_CHOICES: dict[str, set] = {
    "new_chat_scope": {"all", "last_collection"},
    "theme": {"light", "dark", "system"},
}


def _engine(request: Request):
    return request.app.state.db


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/v1/system")
def system(request: Request) -> dict:
    hw = hardware.detect(request.app.state.settings.data_dir)
    info = hardware.as_dict(hw)
    # The chat engine is MLX only when this Mac has it; otherwise llama.cpp (on Metal).
    mlx = mlx_available()
    info["engine"] = "mlx" if mlx else "llama.cpp"
    return {
        "hardware": info,
        "recommended_chat_model": catalogue.recommended_chat_model(hw.memory_mb, mlx),
    }


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


def _collection_rows(conn, where: str = "", params: dict | None = None) -> list[dict]:
    rows = conn.execute(
        text(
            "SELECT c.id, c.name, c.description, c.created_at, c.updated_at,"
            " COUNT(cf.file_id) AS file_count"
            " FROM collections c LEFT JOIN collection_files cf ON cf.collection_id = c.id"
            f" {where} GROUP BY c.id ORDER BY c.name COLLATE NOCASE"
        ),
        params or {},
    )
    return [dict(r._mapping) for r in rows]


@router.get("/v1/collections")
def list_collections(request: Request) -> dict:
    with _engine(request).connect() as conn:
        return {"collections": _collection_rows(conn)}


@router.post("/v1/collections", status_code=201)
def create_collection(body: CollectionIn, request: Request) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Name can't be blank")
    now = now_ms()
    new_id = uuid7()
    try:
        with _engine(request).begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO collections (id, name, description, created_at, updated_at)"
                    " VALUES (:id, :name, :description, :now, :now)"
                ),
                {"id": new_id, "name": name, "description": body.description, "now": now},
            )
    except IntegrityError as exc:
        raise HTTPException(409, "A collection with this name already exists") from exc
    with _engine(request).connect() as conn:
        return _collection_rows(conn, "WHERE c.id = :id", {"id": new_id})[0]


@router.get("/v1/collections/{collection_id}/delete-preview")
def delete_collection_preview(collection_id: str, request: Request) -> dict:
    """How many files and chats deleting this collection removes (M1-20)."""
    try:
        return request.app.state.importer.delete_collection_preview(collection_id)
    except KeyError as exc:
        raise HTTPException(404, "No such collection") from exc


@router.delete("/v1/collections/{collection_id}", status_code=204)
def delete_collection(collection_id: str, request: Request) -> None:
    # M1-20: removes the collection, its files' passages, vectors and chats from
    # Burrow's index. The original files on disk stay where they are.
    try:
        request.app.state.importer.delete_collection(collection_id)
    except KeyError as exc:
        raise HTTPException(404, "No such collection") from exc


@router.get("/v1/settings")
def get_settings(request: Request) -> dict:
    values = dict(SETTING_DEFAULTS)
    with _engine(request).connect() as conn:
        for key, value in conn.execute(text("SELECT key, value FROM settings")):
            if key in values:
                values[key] = json.loads(value)
    return {"settings": values}


class SettingIn(BaseModel):
    value: Any


@router.put("/v1/settings/{key}")
def put_setting(key: str, body: SettingIn, request: Request) -> dict:
    if key not in SETTING_DEFAULTS:
        raise HTTPException(404, "Unknown setting")
    default = SETTING_DEFAULTS[key]
    if isinstance(default, bool) and not isinstance(body.value, bool):
        raise HTTPException(422, "Expected true or false")
    if key in SETTING_CHOICES and body.value not in SETTING_CHOICES[key]:
        raise HTTPException(422, f"Expected one of {sorted(SETTING_CHOICES[key])}")
    with _engine(request).begin() as conn:
        conn.execute(
            text(
                "INSERT INTO settings (key, value, updated_at) VALUES (:k, :v, :t)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
                " updated_at = excluded.updated_at"
            ),
            {"k": key, "v": json.dumps(body.value), "t": now_ms()},
        )
    return {"key": key, "value": body.value}
