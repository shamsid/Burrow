"""Chat: answers from passages with checked citations, fitting, streaming and the store."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from burrow_engine.app import create_app
from burrow_engine.chat.citations import renumber, strip_thinking
from burrow_engine.chat.prompt import SYSTEM_PROMPT, ContextTooSmall, build
from burrow_engine.chat.service import make_title
from burrow_engine.ingest.embedder import HashEmbedder
from burrow_engine.models.chat import ChatUnavailable
from burrow_engine.search.service import Hit, SearchResult
from tests.conftest import TOKEN
from tests.fixtures import text_pdf
from tests.test_search import WordReranker, docs, index  # noqa: F401 - docs is a fixture


class ScriptedModel:
    """A chat model that answers with fixed pieces and records what it was sent.

    Tokens are words, so tests can reason about what fits.
    """

    model_id = "test-chat"

    def __init__(self, pieces=("The notice period is sixty days [1].",), context_length=4096):
        self.pieces = list(pieces)
        self.context_length = context_length
        self.calls: list[list[dict]] = []
        self.gate: threading.Event | None = None  # when set, waits after the first piece

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def stream(self, messages, max_tokens):
        self.calls.append(messages)
        for i, piece in enumerate(self.pieces):
            yield piece
            if i == 0 and self.gate is not None:
                self.gate.wait(5)


class DownModel(ScriptedModel):
    def stream(self, messages, max_tokens):
        raise ChatUnavailable("connection refused")
        yield  # pragma: no cover


def start(settings, model):
    app = create_app(
        settings,
        embedder=HashEmbedder(),
        start_worker=False,
        reranker=WordReranker(),
        chat_model=model,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return app, client


@pytest.fixture
def model():
    return ScriptedModel()


@pytest.fixture
def chatting(settings, docs, model):  # noqa: F811
    app, client = start(settings, model)
    with client:
        ids = index(app, client, docs)
        yield app, client, model, ids


def new_chat(client, **body) -> str:
    response = client.post("/v1/chats", json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def ask(client, chat_id, question) -> list[tuple[str, dict]]:
    response = client.post(f"/v1/chats/{chat_id}/messages", json={"content": question})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.strip().split("\n\n"):
        kind, data = block.split("\n", 1)
        events.append((kind.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def last(events, kind):
    return [data for k, data in events if k == kind][-1]


def hit(n: int, text: str = "word " * 10, page: int | None = None) -> Hit:
    return Hit(
        passage_id=f"p{n}",
        file_id="f",
        file_name="file.pdf",
        text=text,
        heading_path=None,
        kind="text",
        page_start=page,
        page_end=page,
        is_ocr=False,
        score=0.9,
        fused_score=0.1,
        matched_by=["keyword"],
    )


# Pieces --------------------------------------------------------------------


def test_citations_are_checked_and_renumbered():
    text, order = renumber("Rent is due [3]. Late fees [1, 3] apply [9]. See [x](y) and [2](#).", 3)
    assert text == "Rent is due [1]. Late fees [2][1] apply. See [x](y) and [2](#)."
    assert order == [3, 1]
    assert renumber("Nothing cited.", 2) == ("Nothing cited.", [])
    assert renumber("Only [7].", 2) == ("Only.", [])


def test_thinking_is_hidden():
    assert strip_thinking("<think>hmm") == ""
    assert strip_thinking("<thi") == ""
    assert strip_thinking("<think>hmm</think>\n\nThe answer") == "The answer"
    assert strip_thinking("Plain answer") == "Plain answer"


def test_prompt_keeps_passages_by_rank_and_counts_the_rest():
    model = ScriptedModel(context_length=700)  # 256 kept for the answer
    hits = [hit(i, "word " * 40) for i in range(1, 6)]
    prompt = build(model, "What does it say?", hits)
    assert 1 <= len(prompt.kept) < 5
    assert prompt.kept == hits[: len(prompt.kept)]
    assert prompt.dropped == 5 - len(prompt.kept)
    user = prompt.messages[-1]["content"]
    assert user.startswith("Sources:") and "[1] file.pdf" in user
    assert user.endswith("Question: What does it say?")
    assert prompt.messages[0]["role"] == "system"
    assert prompt.tokens_in + prompt.max_tokens <= model.context_length


def test_prompt_labels_pages_and_fits_history_newest_first():
    model = ScriptedModel(context_length=4096)
    history = [
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "first answer"},
        {"role": "user", "content": "second question"},
        {"role": "assistant", "content": "second answer"},
    ]
    prompt = build(model, "third question", [hit(1, page=14)], history)
    assert "[1] file.pdf, page 14" in prompt.messages[-1]["content"]
    assert [m["content"] for m in prompt.messages[1:-1]] == [m["content"] for m in history]

    # 605 tokens plus the system prompt leaves room for one question and answer.
    tight = ScriptedModel(context_length=605 + len(SYSTEM_PROMPT.split()))
    prompt = build(tight, "third question", [hit(1)], history)
    # Room for two more turns: the newest question and answer, never an answer alone.
    assert [m["content"] for m in prompt.messages[1:-1]] == ["second question", "second answer"]


def test_prompt_with_no_room_for_one_passage():
    with pytest.raises(ContextTooSmall):
        build(ScriptedModel(context_length=300), "q", [hit(1, "word " * 400)])


def test_titles_come_from_the_first_question():
    assert make_title("  What is the   notice period? ") == "What is the notice period?"
    long = make_title("word " * 30)
    assert len(long) <= 61 and long.endswith("…")


# Answers -------------------------------------------------------------------


def test_answer_streams_with_checked_citations(chatting):
    _app, client, model, (_c, _t, files) = chatting
    model.pieces = ["Either party gives ", "sixty days notice [1] [7]", " by post [1]."]
    chat_id = new_chat(client)
    events = ask(client, chat_id, "How much notice must be given to end the lease?")
    kinds = [k for k, _ in events]
    assert kinds[:3] == ["status", "status", "sources"]
    assert kinds[-1] == "done" and "token" in kinds
    assert "".join(d["text"] for k, d in events if k == "token") == "".join(model.pieces)

    sources = last(events, "sources")
    assert sources["mode"] == "search" and sources["passages"] >= 1
    assert sources["passages_dropped"] == 0

    message = last(events, "done")["message"]
    assert message["content"] == "Either party gives sixty days notice [1] by post [1]."
    assert message["not_found"] is False and message["model_id"] == "test-chat"
    [citation] = message["citations"]
    assert citation["number"] == 1 and citation["file_id"] == files["lease.md"]
    assert citation["file_name"] == "lease.md" and "sixty days" in citation["excerpt"]
    assert citation["heading_path"].endswith("2.1 Notice period")

    # The model was sent the numbered sources and the question.
    sent = model.calls[0][-1]["content"]
    assert "[1] lease.md" in sent and sent.endswith("to end the lease?")

    chat = client.get(f"/v1/chats/{chat_id}").json()
    assert chat["title"] == "How much notice must be given to end the lease?"
    assert [m["role"] for m in chat["messages"]] == ["user", "assistant"]
    assert chat["messages"][1]["citations"][0]["passage_id"] == citation["passage_id"]


def test_follow_up_questions_send_the_earlier_turns(chatting):
    _app, client, model, _ids = chatting
    chat_id = new_chat(client)
    ask(client, chat_id, "What is the monthly rent?")
    ask(client, chat_id, "And the late payment fee?")
    second = model.calls[1]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "user"]
    assert second[1]["content"] == "What is the monthly rent?"


def test_a_weak_match_still_asks_the_model(chatting):
    # "What is the bank name?" matches no passage well, but the answer may be there.
    _app, client, model, _ids = chatting
    model.pieces = ["I couldn't find the kitchen wallpaper in the documents."]
    chat_id = new_chat(client)
    events = ask(client, chat_id, "What colour is the kitchen wallpaper?")
    assert len(model.calls) == 1
    assert "weak_match" in last(events, "sources")["notes"]
    message = last(events, "done")["message"]
    assert message["not_found"] is False
    assert message["content"] == "I couldn't find the kitchen wallpaper in the documents."


def test_not_found_without_any_passage_skips_the_model(chatting):
    app, _client, _model, _ids = chatting
    service = app.state.chats
    nothing = SearchResult("q", "all", "none", False, False, [], [], [], 0)
    notes: list[str] = []
    assert service._searched(nothing, notes) == [] and notes == []


def test_the_first_passage_of_a_file_goes_with_its_answer(chatting):
    # Who a document is from is usually at its top, not in the passage that matched.
    _app, client, model, _ids = chatting
    chat_id = new_chat(client)
    ask(client, chat_id, "How much notice must be given to end the lease?")
    sent = model.calls[0][-1]["content"]
    assert "Oak Lane Homes" in sent
    assert sent.index("[1] lease.md") < sent.index("Oak Lane Homes")


def test_scope_limits_the_sources(chatting):
    _app, client, model, (_c, travel, files) = chatting
    chat_id = new_chat(client, scope={"type": "collection", "id": travel})
    model.pieces = ["Flights leave at 7 [1]."]
    message = last(ask(client, chat_id, "When do flights leave Manchester?"), "done")["message"]
    assert {c["file_id"] for c in message["citations"]} == {files["trip.txt"]}
    assert "lease.md" not in model.calls[0][-1]["content"]

    chat = client.patch(f"/v1/chats/{chat_id}", json={"scope": {"type": "all"}}).json()
    assert chat["scope"] == {"type": "all"}


def test_left_out_passages_are_counted(settings, docs):  # noqa: F811
    model = ScriptedModel(pieces=["Rent is 1,200 dollars [1]."], context_length=505 + len(SYSTEM_PROMPT.split()))
    app, client = start(settings, model)
    with client:
        index(app, client, docs)
        chat_id = new_chat(client)
        events = ask(client, chat_id, "dollars due monthly rent fee deposit notice")
        sources = last(events, "sources")
        assert sources["passages_dropped"] >= 1
        assert last(events, "done")["message"]["passages_dropped"] == sources["passages_dropped"]


def test_whole_document_sends_every_passage_in_order(chatting):
    _app, client, model, (_c, _t, files) = chatting
    chat_id = new_chat(
        client, scope={"type": "files", "ids": [files["lease.md"]]}, whole_document=True
    )
    model.pieces = ["It is a lease [1] with a notice period [3]."]
    events = ask(client, chat_id, "Summarise this document")
    sources = last(events, "sources")
    assert sources["mode"] == "whole_document" and sources["files"] == 1
    sent = model.calls[0][-1]["content"]
    assert sent.index("Oak Lane Homes") < sent.index("sixty days")
    message = last(events, "done")["message"]
    assert [c["number"] for c in message["citations"]] == [1, 2]


def test_whole_document_too_long_falls_back_to_search(settings, docs):  # noqa: F811
    model = ScriptedModel(pieces=["Sixty days [1]."], context_length=505 + len(SYSTEM_PROMPT.split()))
    app, client = start(settings, model)
    with client:
        _c, _t, files = index(app, client, docs)
        chat_id = new_chat(
            client,
            scope={"type": "files", "ids": [files["lease.md"], files["invoices.md"]]},
            whole_document=True,
        )
        events = ask(client, chat_id, "notice period sixty days")
        sources = last(events, "sources")
        assert sources["mode"] == "search"
        assert "whole_document_too_long" in sources["notes"]
        assert sources["too_long_files"] == ["invoices.md", "lease.md"]


def test_chat_model_not_running(settings, docs):  # noqa: F811
    app, client = start(settings, None)
    with client:
        index(app, client, docs)
        chat_id = new_chat(client)
        error = last(ask(client, chat_id, "What is the monthly rent?"), "error")
        assert error["code"] == "chat_model_not_running"
        assert "No chat model" in error["message"]
        assert client.get(f"/v1/chats/{chat_id}").json()["messages"] == []


def test_a_broken_stream_says_so(settings, docs):  # noqa: F811
    app, client = start(settings, DownModel())
    with client:
        index(app, client, docs)
        chat_id = new_chat(client)
        error = last(ask(client, chat_id, "What is the monthly rent?"), "error")
        assert error["code"] == "chat_model_not_running"


def test_stop_keeps_what_was_written(chatting):
    app, client, model, _ids = chatting
    model.pieces = ["The rent is ", "1,200 dollars [1].", " More words."]
    model.gate = threading.Event()
    chat_id = new_chat(client)
    service = app.state.chats
    stream = service.ask(chat_id, "What is the monthly rent?")
    seen = []
    for event in stream:
        seen.append(event)
        if event["type"] == "token":
            assert (
                client.post(f"/v1/chats/{chat_id}/messages", json={"content": "x"}).status_code
                == 409
            )
            assert client.post(f"/v1/chats/{chat_id}/stop").json() == {"stopped": True}
            model.gate.set()
    done = seen[-1]
    assert done["type"] == "done" and "stopped" in done["message"]["notes"]
    assert done["message"]["content"] == "The rent is"
    assert client.post(f"/v1/chats/{chat_id}/stop").json() == {"stopped": False}


def test_closing_the_stream_saves_the_answer(chatting):
    app, client, model, _ids = chatting
    model.pieces = ["The rent is ", "1,200 dollars [1]."]
    chat_id = new_chat(client)
    stream = app.state.chats.ask(chat_id, "What is the monthly rent?")
    for event in stream:
        if event["type"] == "token":
            break
    stream.close()  # the screen went away mid-answer
    messages = client.get(f"/v1/chats/{chat_id}").json()["messages"]
    assert messages[-1]["role"] == "assistant" and messages[-1]["content"] == "The rent is"


def test_chat_store(chatting):
    _app, client, _m, (contracts, _t, _f) = chatting
    first = new_chat(client)
    second = new_chat(client, scope={"type": "collection", "id": contracts})
    ask(client, first, "What is the monthly rent?")
    listed = client.get("/v1/chats").json()["chats"]
    assert [c["id"] for c in listed] == [first, second]  # most recent first
    assert listed[0]["message_count"] == 2

    renamed = client.patch(
        f"/v1/chats/{second}", json={"title": "Contracts", "whole_document": True}
    )
    assert renamed.json()["title"] == "Contracts" and renamed.json()["whole_document"] is True

    assert client.delete(f"/v1/chats/{first}").status_code == 204
    assert client.get(f"/v1/chats/{first}").status_code == 404
    assert [c["id"] for c in client.get("/v1/chats").json()["chats"]] == [second]


def test_bad_chats_and_questions(chatting):
    _app, client, _m, (_c, _t, files) = chatting
    assert (
        client.post("/v1/chats", json={"scope": {"type": "collection", "id": "nope"}}).status_code
        == 404
    )
    assert (
        client.post("/v1/chats", json={"scope": {"type": "files", "ids": ["nope"]}}).status_code
        == 404
    )
    assert client.post("/v1/chats", json={"scope": {"type": "files"}}).status_code == 422
    assert client.post("/v1/chats/nope/messages", json={"content": "hi"}).status_code == 404
    chat_id = new_chat(client)
    assert client.post(f"/v1/chats/{chat_id}/messages", json={"content": "  "}).status_code == 422

    # A chat scoped to a file that's since been removed says so.
    scoped = new_chat(client, scope={"type": "files", "ids": [files["trip.txt"]]})
    client.delete(f"/v1/files/{files['trip.txt']}")
    assert (
        client.post(f"/v1/chats/{scoped}/messages", json={"content": "flights"}).status_code == 404
    )


def test_source_viewer_shows_the_passage_in_place(chatting):
    _app, client, _m, _ids = chatting
    chat_id = new_chat(client)
    citation = last(ask(client, chat_id, "notice period sixty days"), "done")["message"][
        "citations"
    ][0]
    context = client.get(f"/v1/passages/{citation['passage_id']}/context").json()
    assert context["file"]["name"] == "lease.md"
    cited = [p for p in context["passages"] if p["cited"]]
    assert len(cited) == 1 and cited[0]["id"] == citation["passage_id"]
    assert client.get("/v1/passages/nope/context").status_code == 404


def test_source_viewer_shows_the_whole_page_of_a_pdf(settings, tmp_path):
    pdf = text_pdf(
        tmp_path / "report.pdf",
        [
            ["Annual report", "Revenue grew by 12 percent."],
            ["Page two", "The office moved to Leeds."],
        ],
    )
    app, client = start(settings, ScriptedModel(pieces=["Leeds [1]."]))
    with client:
        client.post("/v1/imports", json={"paths": [str(pdf)]})
        app.state.importer.drain()
        app.state.importer._finish_batch_if_idle()
        chat_id = new_chat(client)
        citation = last(ask(client, chat_id, "Where did the office move?"), "done")["message"][
            "citations"
        ][0]
        assert citation["page_start"] == 1
        context = client.get(f"/v1/passages/{citation['passage_id']}/context").json()
        assert context["file"]["page_count"] == 2 and context["page_start"] == 1
        assert any("Leeds" in p["text"] for p in context["passages"])


def test_chat_never_opens_a_network_connection(chatting, monkeypatch):
    import socket

    _app, client, _m, _ids = chatting

    def refuse(*_args, **_kwargs):
        raise AssertionError("chat tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    chat_id = new_chat(client)
    assert last(ask(client, chat_id, "What is the monthly rent?"), "done")


# The chat server's own words reach the screen, not just "stopped before answering".


def http_model(handler, tmp_path=None, log=""):
    import httpx

    from burrow_engine.models.chat import HttpChatModel

    log_path = None
    if tmp_path is not None:
        log_path = tmp_path / "chat-server.log"
        log_path.write_text(log)
    model = HttpChatModel("http://127.0.0.1:9", "test-chat", 4096, log_path=log_path)
    model._client._transport = httpx.MockTransport(handler)
    return model


def sse(*chunks, done=True):
    import httpx

    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    if done:
        lines.append("data: [DONE]\n\n")
    return httpx.Response(200, text="".join(lines), headers={"content-type": "text/event-stream"})


def answer(text=None, reasoning=None, finish=None):
    delta = {}
    if text:
        delta["content"] = text
    if reasoning:
        delta["reasoning_content"] = reasoning
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


def test_thinking_is_turned_off_and_the_answer_streams():
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return sse(answer("The rent "), answer("is 1,200.", finish="stop"))

    model = http_model(handler)
    assert "".join(model.stream([{"role": "user", "content": "q"}], 100)) == "The rent is 1,200."
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}


def test_a_model_that_only_thinks_says_so():
    model = http_model(
        lambda r: sse(answer(reasoning="Let me look"), answer(reasoning="...", finish="length"))
    )
    with pytest.raises(ChatUnavailable, match="whole answer length thinking"):
        list(model.stream([], 100))


def test_the_server_error_is_passed_on():
    model = http_model(
        lambda r: __import__("httpx").Response(
            400, json={"error": {"message": "the request exceeds the available context size"}}
        )
    )
    with pytest.raises(ChatUnavailable, match="400: the request exceeds the available context"):
        list(model.stream([], 100))
    model = http_model(lambda r: sse({"error": {"message": "out of memory"}}, done=False))
    with pytest.raises(ChatUnavailable, match="reported an error: out of memory"):
        list(model.stream([], 100))


def test_a_server_that_stops_mid_answer_points_to_its_log(tmp_path):
    model = http_model(
        lambda r: sse(answer("The rent"), done=False),
        tmp_path,
        log="loading model\nggml_metal: failed to allocate buffer\n",
    )
    with pytest.raises(ChatUnavailable) as stopped:
        list(model.stream([], 100))
    assert "stopped in the middle of the answer" in str(stopped.value)
    assert "chat-server.log" in str(stopped.value)
    assert "failed to allocate buffer" in str(stopped.value)


class ThinkingOnlyModel(ScriptedModel):
    def stream(self, messages, max_tokens):
        raise ChatUnavailable(
            "The model used its whole answer length thinking and wrote no answer."
        )
        yield  # pragma: no cover


def test_the_reason_reaches_the_screen(settings, docs):  # noqa: F811
    app, client = start(settings, ThinkingOnlyModel())
    with client:
        index(app, client, docs)
        chat_id = new_chat(client)
        error = last(ask(client, chat_id, "What is the monthly rent?"), "error")
        assert error["message"] == (
            "The chat model stopped before answering. "
            "The model used its whole answer length thinking and wrote no answer."
        )


def test_an_unclosed_think_block_is_not_an_empty_answer(settings, docs):  # noqa: F811
    app, client = start(settings, ScriptedModel(pieces=["<think>The rent is in clause 4"]))
    with client:
        index(app, client, docs)
        chat_id = new_chat(client)
        error = last(ask(client, chat_id, "What is the monthly rent?"), "error")
        assert error["code"] == "no_answer"
        assert "thinking" in error["message"]


def test_the_model_name_sent_is_the_one_the_server_knows():
    import httpx

    from burrow_engine.models.chat import HttpChatModel

    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return sse(answer("Yes.", finish="stop"))

    llama = HttpChatModel("http://127.0.0.1:9", "qwen3.5-9b", 4096)
    llama._client._transport = httpx.MockTransport(handler)
    list(llama.stream([], 10))
    assert sent["model"] == "qwen3.5-9b"

    # mlx_lm.server would look any other name up on Hugging Face, which is off.
    mlx = HttpChatModel("http://127.0.0.1:9", "qwen3.5-9b", 4096, request_model="default_model")
    mlx._client._transport = httpx.MockTransport(handler)
    list(mlx.stream([], 10))
    assert sent["model"] == "default_model"
    assert mlx.model_id == "qwen3.5-9b"


def test_an_mlx_chat_server_is_asked_for_the_model_it_started_with(settings, tmp_path):
    from burrow_engine.models import servers

    manager = servers.ServerManager(
        settings, ready_path=lambda _id: None, chat_model_id=lambda: "qwen3.5-9b"
    )
    for engine, expected in (("mlx", "default_model"), ("llama.cpp", "qwen3.5-9b")):
        server = servers.Server(
            "chat", "qwen3.5-9b", engine, proc=None, port=9, api_key=None, log_path=tmp_path / "log"
        )
        server.state = "running"
        manager._servers["chat"] = server
        manager.ensure = lambda role, s=server: s
        assert manager.chat_model().request_model == expected
