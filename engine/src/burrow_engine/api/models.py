"""Routes for the Models screen (M1-12 to M1-15): the catalogue graded for this
computer, downloads, the chosen chat model and the local model servers."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from burrow_engine import catalogue, hardware
from burrow_engine.ids import now_ms
from burrow_engine.models.servers import ROLES, mlx_available
from burrow_engine.network import NoticeNeeded, OfflineModeOn, purposes

router = APIRouter()


class Confirm(BaseModel):
    confirm_too_large: bool = False


def get_setting(db, key: str, default=None):
    with db.connect() as conn:
        value = conn.execute(text("SELECT value FROM settings WHERE key = :k"), {"k": key}).scalar()
    return default if value is None else json.loads(value)


def put_setting(db, key: str, value) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO settings (key, value, updated_at) VALUES (:k, :v, :t)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
                " updated_at = excluded.updated_at"
            ),
            {"k": key, "v": json.dumps(value), "t": now_ms()},
        )


def _graded(request: Request) -> tuple[hardware.Hardware, list[dict]]:
    hw = hardware.detect(request.app.state.settings.data_dir)
    return hw, catalogue.graded(hw.memory_mb, mlx_available())


def _too_large(model: dict) -> HTTPException:
    return HTTPException(
        409,
        {
            "code": "too_large",
            "message": f"{model['name']} needs more memory than this computer has."
            " It may run very slowly or stop.",
        },
    )


@router.get("/v1/models")
def list_models(request: Request) -> dict:
    state = request.app.state
    hw, models = _graded(request)
    downloads = state.downloads.describe()
    chat_model_id = get_setting(state.db, "chat_model_id")
    out = []
    for model in models:
        d = downloads.get(model["id"]) or {"status": "available", "downloaded_bytes": 0}
        in_use = d["status"] == "ready" and (model["built_in"] or model["id"] == chat_model_id)
        out.append(
            {
                **model,
                "status": d["status"],
                "downloaded_bytes": d.get("downloaded_bytes") or 0,
                "error": d.get("error"),
                "in_use": in_use,
            }
        )
    return {
        "memory_mb": hw.memory_mb,
        "free_disk_mb": hw.free_disk_mb,
        "offline_mode": state.gate.offline(),
        "chat_model_id": chat_model_id,
        "recommended_chat_model": catalogue.recommended_chat_model(hw.memory_mb, mlx_available()),
        "runtime": state.servers.runtime(),
        "servers": state.servers.describe(),
        "models": out,
    }


@router.post("/v1/models/{model_id}/download")
def download(model_id: str, request: Request, body: Confirm | None = None) -> dict:
    _, models = _graded(request)
    model = next((m for m in models if m["id"] == model_id), None)
    if model is None:
        raise HTTPException(404, "No such model")
    if model["fit_label"] == "too_large" and not (body and body.confirm_too_large):
        raise _too_large(model)
    try:
        queued = request.app.state.downloads.start(model_id)
    except OfflineModeOn as exc:
        raise HTTPException(
            409,
            {
                "code": "offline_mode",
                "message": "Offline mode is on. Turn it off to download models.",
            },
        ) from exc
    except NoticeNeeded as exc:
        purpose = purposes()[exc.purpose]
        raise HTTPException(
            409,
            {
                "code": "notice_needed",
                "message": f"Downloading connects to {purpose.destination}.",
                "purpose": purpose.id,
                "destination": purpose.destination,
                "hosts": list(purpose.hosts),
                "sends": purpose.sends,
            },
        ) from exc
    return {"queued": queued}


@router.post("/v1/models/{model_id}/pause", status_code=204)
def pause(model_id: str, request: Request) -> Response:
    if catalogue.get(model_id) is None:
        raise HTTPException(404, "No such model")
    request.app.state.downloads.pause(model_id)
    return Response(status_code=204)


@router.post("/v1/models/retry", status_code=204)
def retry_now(request: Request) -> Response:
    request.app.state.downloads.retry_now()
    return Response(status_code=204)


@router.delete("/v1/models/{model_id}", status_code=204)
def remove(model_id: str, request: Request) -> Response:
    model = catalogue.get(model_id)
    if model is None:
        raise HTTPException(404, "No such model")
    if model.get("built_in"):
        raise HTTPException(409, "Search models are part of Burrow and can't be removed.")
    state = request.app.state
    state.servers.model_removed(model_id)
    state.downloads.remove(model_id)
    if get_setting(state.db, "chat_model_id") == model_id:
        put_setting(state.db, "chat_model_id", None)
    return Response(status_code=204)


@router.post("/v1/models/{model_id}/use")
def use(model_id: str, request: Request, body: Confirm | None = None) -> dict:
    _, models = _graded(request)
    model = next((m for m in models if m["id"] == model_id), None)
    if model is None:
        raise HTTPException(404, "No such model")
    if model["role"] != "chat":
        raise HTTPException(422, "Only chat models can be chosen")
    state = request.app.state
    if not state.downloads.is_ready(model_id):
        raise HTTPException(409, "Download the model first")
    if model["fit_label"] == "too_large" and not (body and body.confirm_too_large):
        raise _too_large(model)
    put_setting(state.db, "chat_model_id", model_id)
    state.servers.chat_model_changed()
    return {"chat_model_id": model_id}


@router.post("/v1/models/servers/{role}/restart", status_code=202)
def restart_server(role: str, request: Request) -> dict:
    if role not in ROLES:
        raise HTTPException(404, "No such server")
    servers = request.app.state.servers
    servers.stop(role)
    servers.start_in_background(role)
    return {"servers": servers.describe()}
