"""The activity log (burrow.log): what goes in, and what stays out."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from burrow_engine import activity_log
from burrow_engine.activity_log import LOGGERS, setup
from burrow_engine.app import create_app
from burrow_engine.ingest.embedder import HashEmbedder
from tests.conftest import TOKEN
from tests.test_chat import ScriptedModel, ask, new_chat
from tests.test_search import WordReranker, docs, index  # noqa: F401 - docs is a fixture


@pytest.fixture
def log_file(tmp_path):
    path = setup(tmp_path / "logs", level="DEBUG", console=False)
    yield path
    for name in LOGGERS:
        logger = logging.getLogger(name)
        for handler in [h for h in logger.handlers if getattr(h, "_burrow", None)]:
            logger.removeHandler(handler)
            handler.close()
        logger.propagate = True
        logger.setLevel(logging.NOTSET)


def read(path) -> str:
    for name in LOGGERS:
        for handler in logging.getLogger(name).handlers:
            handler.flush()
    return path.read_text(encoding="utf-8")


def test_lines_go_to_the_file_once_with_time_level_and_part(log_file):
    setup(log_file.parent, level="DEBUG", console=False)  # a second set-up adds nothing
    logging.getLogger("burrow_engine.chat.service").info("hello")
    logging.getLogger("burrow.import").warning("a file failed")
    text = read(log_file)
    assert log_file.name == "burrow.log"
    [line] = [x for x in text.splitlines() if "hello" in x]
    assert "INFO" in line and "burrow_engine.chat.service: hello" in line
    assert line[:4].isdigit() and line[10] == " "  # 2026-12-18 13:30:01.123
    assert "WARNING burrow.import: a file failed" in text


def test_the_file_rolls_over_at_5_mb_keeping_five(log_file):
    [handler] = [
        h for h in logging.getLogger("burrow_engine").handlers if getattr(h, "_burrow", None)
    ]
    assert handler.maxBytes == 5 * 1024 * 1024 and handler.backupCount == 5
    assert activity_log.MAX_BYTES == handler.maxBytes


def test_activity_is_logged_without_private_words(settings, docs, log_file):  # noqa: F811
    model = ScriptedModel(pieces=["Sixty days [1]."])
    app = create_app(
        settings,
        embedder=HashEmbedder(),
        start_worker=False,
        reranker=WordReranker(),
        chat_model=model,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    with client:
        index(app, client, docs)
        client.post("/v1/search", json={"query": "secret wallpaper colour"})
        chat_id = new_chat(client)
        ask(client, chat_id, "How much notice ends the lease?")
        client.get("/v1/files", headers={"Authorization": "Bearer wrong"})
    text = read(log_file)

    assert "Importing lease.md" in text and "Imported lease.md" in text
    assert "Searched all: hybrid, reranked" in text
    assert f"Chat {chat_id} answered with test-chat" in text
    assert "POST /v1/chats -> 201" in text
    assert "GET /v1/files -> 401" in text  # turned away, still logged
    # Questions, search words, answers and the token stay out.
    for private in ("secret wallpaper", "notice ends the lease", "Sixty days", TOKEN):
        assert private not in text
