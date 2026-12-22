"""Chat history search (M1-17) and no traffic during import and chat (M1-18)."""

from __future__ import annotations

import socket
import time

from sqlalchemy import text

from burrow_engine.chat.history import fts_query, snippet_parts
from tests.test_chat import ask, chatting, model, new_chat, start  # noqa: F401 - fixtures
from tests.test_search import docs, index  # noqa: F401 - docs is a fixture


def found(client, q):
    response = client.get("/v1/chats", params={"q": q})
    assert response.status_code == 200, response.text
    return response.json()["chats"]


def marked(chat):
    return [p["text"] for p in chat["match"]["snippet"] if p["match"]]


def test_query_words_are_quoted_prefixes():
    assert fts_query("notice period") == '"notice"* "period"*'
    assert fts_query('NEAR(rent OR "fee") -x*') == '"NEAR"* "rent"* "OR"* "fee"* "x"*'
    assert fts_query("  ?!  ") is None
    assert snippet_parts("…the \x02notice\x03 period") == [
        {"text": "…the ", "match": False},
        {"text": "notice", "match": True},
        {"text": " period", "match": False},
    ]


def test_search_finds_questions_answers_and_titles(chatting):  # noqa: F811
    _, client, _, _ = chatting
    rent = new_chat(client)
    ask(client, rent, "When is the rent due under the lease?")
    trip = new_chat(client)
    ask(client, trip, "Which hotel is booked for the trip?")

    # A word from one question finds only that chat, with the word marked.
    [hit] = found(client, "hotel")
    assert hit["id"] == trip
    assert hit["title"].startswith("Which hotel")
    assert [w.lower() for w in marked(hit)] == ["hotel"]
    assert hit["match"]["role"] in {"user", "assistant"}

    # A word in both chats' answers finds both; the start of a word matches too.
    assert {c["id"] for c in found(client, "sixty")} == {rent, trip}
    assert {c["id"] for c in found(client, "hot")} == {trip}
    # Every word must match.
    assert found(client, "rent hotel") == []
    # Operators and quotes are taken as plain text, not errors.
    assert [c["id"] for c in found(client, '("rent") under*')] == [rent]
    assert found(client, '"') == []
    # A blank box lists every chat.
    assert len(client.get("/v1/chats", params={"q": "  "}).json()["chats"]) == 2

    # Renaming a chat makes the new title searchable; deleting removes it.
    client.patch(f"/v1/chats/{trip}", json={"title": "Lisbon getaway"})
    assert [c["id"] for c in found(client, "lisbon")] == [trip]
    client.delete(f"/v1/chats/{trip}")
    assert found(client, "lisbon") == []
    assert found(client, "hotel") == []


def test_search_across_1000_chats_is_fast(chatting):  # noqa: F811
    app, client, _, _ = chatting
    with app.state.db.begin() as conn:
        for i in range(1000):
            conn.execute(
                text(
                    "INSERT INTO chats (id, title, created_at, updated_at)"
                    " VALUES (:id, :title, :t, :t)"
                ),
                {"id": f"c{i:04d}", "title": f"Question {i} about clause {i % 37}", "t": i},
            )
            for role, words in (
                ("user", f"What does clause {i % 37} say about payment {i}?"),
                (
                    "assistant",
                    f"Clause {i % 37} says payment {i} is due in {i % 90} days [1]. " * 4,
                ),
            ):
                conn.execute(
                    text(
                        "INSERT INTO messages (id, chat_id, role, content, created_at)"
                        " VALUES (:id, :chat, :role, :content, :t)"
                    ),
                    {
                        "id": f"{role}{i:04d}",
                        "chat": f"c{i:04d}",
                        "role": role,
                        "content": words,
                        "t": i,
                    },
                )
    started = time.perf_counter()
    hits = found(client, "clause payment")
    took = time.perf_counter() - started
    assert len(hits) == 50  # the first page
    assert len({c["id"] for c in hits}) == 50  # each chat once
    assert took < 1.0, f"search took {took:.2f}s"
    assert [c["id"] for c in found(client, "payment 512")] == ["c0512"]


def test_no_traffic_leaves_during_import_and_chat(settings, docs, model, monkeypatch):  # noqa: F811
    """M1-18: with offline mode on, nothing connects beyond this computer."""
    attempts: list[str] = []
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo

    def local(host) -> bool:
        return str(host) in {"127.0.0.1", "::1", "localhost", "0.0.0.0"} or str(host).startswith(
            "/"
        )

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if not local(host):
            attempts.append(f"connect {host}")
            raise OSError("blocked by test")
        return real_connect(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if host is not None and not local(host):
            attempts.append(f"lookup {host}")
            raise OSError("blocked by test")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    app, client = start(settings, model)
    with client:
        assert client.get("/v1/settings").json()["settings"]["offline_mode"] is True
        index(app, client, docs)
        chat_id = new_chat(client)
        ask(client, chat_id, "What is the notice period in the lease?")
        found(client, "notice")
    assert attempts == []
