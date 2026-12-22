"""Search: scope, hybrid keyword plus meaning search, reranking and not found."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from burrow_engine.app import create_app
from burrow_engine.ingest.embedder import HashEmbedder
from burrow_engine.search.service import as_probability, keyword_query, rrf
from tests.conftest import TOKEN
from tests.fixtures import LEASE_MD, text_pdf

INVOICE_MD = """# Invoices

## March

Invoice INV-2024-0042 for 860 dollars is due on 3 March.

## April

Invoice INV-2024-0057 for 410 dollars is due on 2 April.
"""

TRIP_TXT = (
    "The team trip to Lisbon is in May.\n\nFlights leave from Manchester at 7 in the morning."
)


def words(value: str) -> set[str]:
    return {w for w in re.findall(r"\w+", value.lower()) if len(w) > 2}


class WordReranker:
    """Scores a passage by the share of the question's words it contains."""

    model_id = "test-reranker"

    def __init__(self):
        self.calls = 0

    def rerank(self, query, passages, top_n=None):
        self.calls += 1
        wanted = words(query) or {""}
        scores = [(i, len(wanted & words(p)) / len(wanted)) for i, p in enumerate(passages)]
        return sorted(scores, key=lambda s: s[1], reverse=True)


class LogitReranker(WordReranker):
    """Raw scores like a reranker that returns logits."""

    def rerank(self, query, passages, top_n=None):
        return [(i, s * 12 - 6) for i, s in super().rerank(query, passages, top_n)]


class BrokenReranker:
    def rerank(self, query, passages, top_n=None):
        raise RuntimeError("connection refused")


@pytest.fixture
def docs(tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "lease.md").write_text(LEASE_MD, encoding="utf-8")
    (folder / "invoices.md").write_text(INVOICE_MD, encoding="utf-8")
    (folder / "trip.txt").write_text(TRIP_TXT, encoding="utf-8")
    return folder


def start(settings, reranker, embedder=None):
    app = create_app(
        settings, embedder=embedder or HashEmbedder(), start_worker=False, reranker=reranker
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return app, client


def index(app, client, docs):
    """Lease and invoices in "Contracts", the trip in "Travel"."""
    contracts = client.post("/v1/collections", json={"name": "Contracts"}).json()["id"]
    travel = client.post("/v1/collections", json={"name": "Travel"}).json()["id"]
    client.post(
        "/v1/imports",
        json={
            "paths": [str(docs / "lease.md"), str(docs / "invoices.md")],
            "collection_id": contracts,
        },
    )
    client.post("/v1/imports", json={"paths": [str(docs / "trip.txt")], "collection_id": travel})
    app.state.importer.drain()
    app.state.importer._finish_batch_if_idle()
    files = {f["display_name"]: f["id"] for f in client.get("/v1/files").json()["files"]}
    assert len(files) == 3
    return contracts, travel, files


@pytest.fixture
def searchable(settings, docs):
    reranker = WordReranker()
    app, client = start(settings, reranker)
    with client:
        ids = index(app, client, docs)
        yield app, client, reranker, ids


def search(client, query, **scope):
    response = client.post("/v1/search", json={"query": query, **scope})
    assert response.status_code == 200, response.text
    return response.json()


# Pieces --------------------------------------------------------------------


def test_rrf_rewards_passages_found_both_ways():
    fused = rrf({"keyword": ["a", "b", "c"], "meaning": ["c", "d"]})
    assert [pid for pid, _, _ in fused][:1] == ["c"]
    assert {pid: src for pid, _, src in fused}["c"] == ["keyword", "meaning"]
    # b and d tie (both second in their list); ties keep the first list's order.
    assert [pid for pid, _, _ in fused][1:] == ["a", "b", "d"]


def test_keyword_query_drops_operators_but_keeps_codes():
    assert (
        keyword_query('"clause 7(b)" AND §4.2: INV-2024-0042?')
        == "clause 7 b AND 4.2 INV-2024-0042"
    )
    assert keyword_query('"" ^~') == ""


def test_reranker_logits_become_probabilities():
    assert as_probability(0.7) == 0.7
    assert 0.99 < as_probability(6.0) < 1.0
    assert 0.0 < as_probability(-6.0) < 0.01


# Search ------------------------------------------------------------------------


def test_exact_codes_come_first(searchable):
    _app, client, reranker, (_c, _t, files) = searchable
    result = search(client, "When is INV-2024-0042 due?")
    assert result["mode"] == "hybrid" and result["reranked"] and result["found"]
    top = result["results"][0]
    assert top["file_id"] == files["invoices.md"]
    assert "INV-2024-0042" in top["text"]
    assert top["file_name"] == "invoices.md"
    assert top["heading_path"].endswith("March")
    assert "keyword" in top["matched_by"]
    assert 0.0 <= top["score"] <= 1.0
    assert result["notes"] == [] and reranker.calls == 1


def test_results_carry_pages_and_the_heading_path(searchable):
    _app, client, _r, _ids = searchable
    top = search(client, "notice period sixty days")["results"][0]
    assert "sixty days" in top["text"]
    assert top["heading_path"] == "Lease agreement > 2. Termination > 2.1 Notice period"
    assert top["page_start"] is None  # Markdown has no pages
    assert top["kind"] == "text" and top["is_ocr"] is False


def test_pdf_results_name_their_page(settings, tmp_path):
    pdf = text_pdf(
        tmp_path / "report.pdf",
        [
            ["Annual report", "Revenue grew by 12 percent."],
            ["Page two", "The office moved to Leeds."],
        ],
    )
    app, client = start(settings, WordReranker())
    with client:
        client.post("/v1/imports", json={"paths": [str(pdf)]})
        app.state.importer.drain()
        app.state.importer._finish_batch_if_idle()
        top = search(client, "Where did the office move?")["results"][0]
        # Two short pages make one passage, which names both of its pages.
        assert "Leeds" in top["text"] and (top["page_start"], top["page_end"]) == (1, 2)


def test_scope_to_one_collection(searchable):
    _app, client, _r, (contracts, travel, files) = searchable
    inside = search(client, "flights leave Manchester", collection_id=travel)
    assert inside["scope"] == "collection" and inside["found"]
    assert {h["file_id"] for h in inside["results"]} == {files["trip.txt"]}
    outside = search(client, "flights leave Manchester", collection_id=contracts)
    assert all(h["file_id"] != files["trip.txt"] for h in outside["results"] + outside["related"])


def test_scope_to_picked_files(searchable):
    _app, client, _r, (_c, _t, files) = searchable
    result = search(client, "dollars due", file_ids=[files["lease.md"]])
    assert result["scope"] == "files"
    assert {h["file_id"] for h in result["results"] + result["related"]} == {files["lease.md"]}


def test_bad_scopes_and_queries(searchable):
    _app, client, _r, (contracts, _t, files) = searchable
    assert (
        client.post("/v1/search", json={"query": "rent", "collection_id": "nope"}).status_code
        == 404
    )
    assert (
        client.post("/v1/search", json={"query": "rent", "file_ids": ["nope"]}).status_code == 404
    )
    both = {"query": "rent", "collection_id": contracts, "file_ids": [files["lease.md"]]}
    assert client.post("/v1/search", json=both).status_code == 422
    assert client.post("/v1/search", json={"query": "   "}).status_code == 422
    assert client.post("/v1/search", json={"query": "x" * 2001}).status_code == 422


def test_not_found_offers_related_passages(searchable):
    _app, client, _r, _ids = searchable
    result = search(client, "What colour is the kitchen wallpaper?")
    assert result["found"] is False and result["results"] == []
    assert 1 <= len(result["related"]) <= 3


def test_symbols_and_quotes_never_break_search(searchable):
    _app, client, _r, _ids = searchable
    for query in ['"deposit"', "rent: 1,200 + fee^2", "§§ ~ *", "O'Brien (tenant)"]:
        search(client, query)


def test_limit(searchable):
    _app, client, _r, _ids = searchable
    result = client.post("/v1/search", json={"query": "the", "limit": 1}).json()
    assert len(result["results"]) <= 1


def test_removed_files_drop_out(searchable):
    _app, client, _r, (_c, _t, files) = searchable
    client.delete(f"/v1/files/{files['invoices.md']}")
    result = search(client, "INV-2024-0042")
    assert all(h["file_id"] != files["invoices.md"] for h in result["results"] + result["related"])


def test_keyword_only_while_the_search_model_is_off(searchable):
    app, client, _r, (_c, _t, files) = searchable
    app.state.importer.set_embedder(None)
    result = search(client, "INV-2024-0057")
    assert result["mode"] == "keyword" and result["notes"] == ["search_model_not_running"]
    assert result["results"][0]["file_id"] == files["invoices.md"]
    assert result["results"][0]["matched_by"] == ["keyword"]


@pytest.mark.parametrize("reranker", [None, BrokenReranker()])
def test_fused_order_without_a_reranker(settings, docs, reranker):
    app, client = start(settings, reranker)
    with client:
        _c, _t, files = index(app, client, docs)
        result = search(client, "INV-2024-0042")
        assert result["reranked"] is False and result["notes"] == ["reranker_not_running"]
        assert result["found"] and result["related"] == []
        assert result["results"][0]["file_id"] == files["invoices.md"]
        assert all(h["score"] is None for h in result["results"])


def test_logit_scores_still_rank_and_threshold(settings, docs):
    app, client = start(settings, LogitReranker())
    with client:
        index(app, client, docs)
        good = search(client, "INV-2024-0042 due")
        assert good["found"] and 0.5 < good["results"][0]["score"] <= 1.0
        assert search(client, "kitchen wallpaper colour")["found"] is False


def test_empty_library(settings):
    _app, client = start(settings, WordReranker())
    with client:
        result = search(client, "anything")
        assert result["mode"] == "none" and result["found"] is False
        assert result["results"] == [] and result["related"] == []


def test_search_without_the_reranker_model_leaves_its_server_alone(settings, docs):
    """With no reranker downloaded, search goes on and the Models screen shows no failure."""
    app = create_app(settings, embedder=HashEmbedder(), start_worker=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    with client:
        index(app, client, docs)
        result = search(client, "sixty days notice")
        assert result["found"] and result["notes"] == ["reranker_not_running"]
        assert app.state.servers.describe()["reranker"]["state"] == "stopped"


def test_search_never_opens_a_network_connection(searchable, monkeypatch):
    import socket

    _app, client, _r, _ids = searchable

    def refuse(*_args, **_kwargs):
        raise AssertionError("search tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert search(client, "monthly rent")["found"]
