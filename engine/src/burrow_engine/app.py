"""Build the FastAPI app for a given configuration."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from burrow_engine import __version__, catalogue, hardware
from burrow_engine.activity_log import RequestLog
from burrow_engine.api.chats import router as chats_router
from burrow_engine.api.imports import router as imports_router
from burrow_engine.api.models import get_setting, put_setting
from burrow_engine.api.models import router as models_router
from burrow_engine.api.network import router as network_router
from burrow_engine.api.routes import router
from burrow_engine.api.search import router as search_router
from burrow_engine.api.security import LocalOnlyMiddleware
from burrow_engine.api.updates import router as updates_router
from burrow_engine.chat import ChatService
from burrow_engine.config import Settings
from burrow_engine.ingest import embedder as embedders
from burrow_engine.ingest.importer import Importer
from burrow_engine.ingest.vectors import VectorStore
from burrow_engine.models import servers as model_servers
from burrow_engine.models.chat import ChatModel
from burrow_engine.models.downloads import DownloadManager
from burrow_engine.network import NetworkGate
from burrow_engine.search import SearchService
from burrow_engine.search.service import Reranker
from burrow_engine.storage.db import make_engine, migrate

# The Tauri webview's origins on each OS, plus the Vite dev server.
ALLOWED_ORIGINS = [
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


# Docling and the libraries under it must never download anything on their
# own: models arrive through the model manager, behind the network gate.
for _name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
    os.environ.setdefault(_name, "1")

_FROM_ENVIRONMENT = object()


def create_app(
    settings: Settings,
    embedder: embedders.Embedder | None | object = _FROM_ENVIRONMENT,
    start_worker: bool = True,
    reranker: Reranker | None | object = _FROM_ENVIRONMENT,
    chat_model: ChatModel | None | object = _FROM_ENVIRONMENT,
) -> FastAPI:
    settings.ensure_folders()
    migrate(settings.db_path, backups=settings.data_dir / "backups")
    db = make_engine(settings.db_path)
    if embedder is _FROM_ENVIRONMENT:
        embedder = embedders.from_environment()
    vectors = VectorStore(settings.data_dir / "lance")
    importer = Importer(settings, db, vectors, embedder)

    # Models: downloads go through the network gate; the servers run the
    # downloaded models. The embedding server feeds the import queue, unless an
    # embedder was given (tests) or set with BURROW_EMBED_URL.
    gate = NetworkGate.from_db(db)
    downloads = DownloadManager(
        settings,
        db,
        gate,
        mlx_available=model_servers.mlx_available,
        memory_mb=lambda: hardware.detect(settings.data_dir).memory_mb,
    )
    servers = model_servers.ServerManager(
        settings,
        ready_path=downloads.ready_path,
        chat_model_id=lambda: get_setting(db, "chat_model_id"),
        set_embedder=importer.set_embedder if embedder is None else None,
    )

    def first_chat_model(model_id: str) -> None:
        # M1-12: the first chat model that finishes downloading is the one in use.
        model = catalogue.get(model_id)
        if model and model["role"] == "chat" and not get_setting(db, "chat_model_id"):
            put_setting(db, "chat_model_id", model_id)

    downloads.on_ready += [first_chat_model, servers.model_ready]

    # Search uses the same embedder as import, and the reranking server when
    # its model is downloaded (tests pass their own reranker, or None).
    def running_reranker() -> Reranker | None:
        if reranker is not _FROM_ENVIRONMENT:
            return reranker  # type: ignore[return-value]
        return servers.reranker_if_ready()

    search = SearchService(db, vectors, lambda: importer.embedder, running_reranker)

    # Chat starts the chat model on first use (tests pass their own model, or
    # None for "no chat model downloaded").
    def running_chat_model() -> ChatModel:
        if chat_model is _FROM_ENVIRONMENT:
            return servers.chat_model()
        if chat_model is None:
            raise model_servers.ServerUnavailable("No chat model is downloaded yet.")
        return chat_model  # type: ignore[return-value]

    chats = ChatService(
        db, search, running_chat_model, unavailable=(model_servers.ServerUnavailable,)
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            importer.start()
            downloads.run()
            servers.run()
        try:
            yield
        finally:
            servers.stop_all()
            downloads.stop()
            importer.stop()
            db.dispose()

    app = FastAPI(
        title="Burrow engine",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.importer = importer
    app.state.gate = gate
    app.state.downloads = downloads
    app.state.servers = servers
    app.state.search = search
    app.state.chats = chats
    app.include_router(router)
    app.include_router(imports_router)
    app.include_router(models_router)
    app.include_router(search_router)
    app.include_router(chats_router)
    app.include_router(network_router)
    app.include_router(updates_router)
    # Added last so it runs first: CORS answers preflights before the token check.
    app.add_middleware(LocalOnlyMiddleware, token=settings.token)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    # Outermost, so requests the token check turns away are logged too.
    app.add_middleware(RequestLog)
    return app
