"""HTTP routes for file import and the library's file list (M1-01 to M1-05).

The screens send paths, never file bytes: the engine reads the files where
they are and keeps only their passages and vectors.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

router = APIRouter()


def _importer(request: Request):
    return request.app.state.importer


class ImportIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=10_000)
    collection_id: str | None = None


@router.post("/v1/imports", status_code=202)
def start_import(body: ImportIn, request: Request) -> dict:
    try:
        counts = _importer(request).register(body.paths, body.collection_id)
    except KeyError as exc:
        raise HTTPException(404, "No such collection") from exc
    return counts


@router.get("/v1/imports")
def import_status(request: Request) -> dict:
    return _importer(request).status()


@router.post("/v1/imports/pause")
def pause_imports(request: Request) -> dict:
    _importer(request).pause()
    return _importer(request).status()


@router.post("/v1/imports/resume")
def resume_imports(request: Request) -> dict:
    _importer(request).resume()
    return _importer(request).status()


FILE_COLUMNS = (
    "f.id, f.path, f.display_name, f.mime_type, f.size_bytes, f.status, f.error_step,"
    " f.error_message, f.page_count, f.needs_ocr, f.title, f.created_at, f.indexed_at"
)


@router.get("/v1/files")
def list_files(request: Request, collection_id: str | None = None, limit: int = 500) -> dict:
    limit = max(1, min(limit, 5000))
    where, params = "", {"limit": limit}
    if collection_id:
        where = " WHERE f.id IN (SELECT file_id FROM collection_files WHERE collection_id = :c)"
        params["c"] = collection_id
    with request.app.state.db.connect() as conn:
        rows = conn.execute(
            text(
                f"SELECT {FILE_COLUMNS} FROM files f{where} ORDER BY f.created_at DESC,"
                " f.id DESC LIMIT :limit"
            ),
            params,
        ).all()
        links: dict[str, list[str]] = {}
        for link in conn.execute(text("SELECT file_id, collection_id FROM collection_files")):
            links.setdefault(link.file_id, []).append(link.collection_id)
        total = conn.execute(
            text(f"SELECT COUNT(*) FROM files f{where}"),
            {k: v for k, v in params.items() if k != "limit"},
        ).scalar()
    files = []
    for row in rows:
        item = dict(row._mapping)
        item["needs_ocr"] = bool(item["needs_ocr"])
        item["collection_ids"] = sorted(links.get(row.id, []))
        files.append(item)
    return {"files": files, "total": total}


@router.post("/v1/files/{file_id}/retry", status_code=202)
def retry_file(file_id: str, request: Request) -> dict:
    try:
        _importer(request).retry(file_id)
    except KeyError as exc:
        raise HTTPException(404, "No such file") from exc
    return {"file_id": file_id, "status": "queued"}


@router.delete("/v1/files/{file_id}", status_code=204)
def remove_file(file_id: str, request: Request) -> None:
    # Removes the file from Burrow's index only. The original stays on disk.
    try:
        _importer(request).remove_file(file_id)
    except KeyError as exc:
        raise HTTPException(404, "No such file") from exc
