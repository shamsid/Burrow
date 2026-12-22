import json
import os
import socket
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from burrow_engine.app import create_app
from burrow_engine.ingest import parsers
from burrow_engine.ingest.blocks import Block, ParsedDocument
from burrow_engine.ingest.chunker import chunk_document, count_tokens
from burrow_engine.ingest.embedder import HashEmbedder
from burrow_engine.ingest.vectors import table_name

from .conftest import TOKEN
from .fixtures import LEASE_MD, scanned_pdf, text_pdf, word_doc

SCANNED_LINES = [
    "Termination Notice",
    "",
    "The tenant must give sixty days written notice",
    "before leaving the property at 14 Oak Lane.",
]


@pytest.fixture
def docs(tmp_path):
    folder = tmp_path / "contracts"
    (folder / "nested").mkdir(parents=True)
    (folder / "lease.md").write_text(LEASE_MD, encoding="utf-8")
    (folder / "notes.txt").write_text(
        "Call the landlord on Monday.\n\nThe boiler was serviced in March.", encoding="utf-8"
    )
    word_doc(folder / "nested" / "contract.docx")
    text_pdf(
        folder / "report.pdf",
        [
            ["Annual report", "Revenue grew by 12 percent in 2026."],
            ["Page two", "The office moved to Leeds in June."],
        ],
    )
    scanned_pdf(folder / "nested" / "scanned-letter.pdf", SCANNED_LINES)
    (folder / "photo.heic").write_bytes(b"not supported")
    (folder / ".hidden.md").write_text("# Secret", encoding="utf-8")
    return folder


def make_client(settings, embedder):
    app = create_app(settings, embedder=embedder, start_worker=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return app, client


@pytest.fixture
def engine_app(settings):
    app, client = make_client(settings, HashEmbedder())
    with client:
        yield app, client


def rows(app, sql, **params):
    with app.state.db.connect() as conn:
        return conn.execute(text(sql), params).all()


def files_by_name(client):
    return {f["display_name"]: f for f in client.get("/v1/files").json()["files"]}


# Chunking ------------------------------------------------------------------


def test_chunks_keep_heading_paths_and_whole_sentences():
    doc = parsers.parse_markdown(LEASE_MD)
    chunks = chunk_document(doc)
    paths = [c.heading_path for c in chunks]
    assert "Lease agreement > 1. Rent" in paths
    assert "Lease agreement > 2. Termination > 2.1 Notice period" in paths
    table = next(c for c in chunks if c.kind == "table")
    assert table.text.startswith("| Item | Amount |")
    assert "Deposit" in table.text


def test_long_sections_split_at_sentences_with_overlap():
    sentences = [f"Clause {i} says the tenant pays item number {i} on time." for i in range(80)]
    doc = ParsedDocument(
        blocks=[
            Block(kind="heading", text="Terms", level=1),
            Block(kind="text", text=" ".join(sentences), page=3),
        ]
    )
    chunks = chunk_document(doc, size=100, overlap=20)
    assert len(chunks) > 5
    for chunk in chunks:
        assert chunk.token_count <= 100
        assert chunk.text.startswith("Clause ")  # never starts mid-sentence
        assert chunk.heading_path == "Terms"
        assert chunk.page_start == 3
    # The overlap repeats the last sentence of the passage before.
    last_sentence = chunks[0].text.rsplit("Clause ", 1)[1]
    assert chunks[1].text.startswith("Clause " + last_sentence)


def test_large_tables_repeat_their_header():
    rows_ = [["Name", "Amount"]] + [[f"Person {i}", str(i * 10)] for i in range(200)]
    doc = ParsedDocument(blocks=[Block(kind="table", rows=rows_)])
    chunks = chunk_document(doc, size=120, overlap=0)
    assert len(chunks) > 3
    assert all(c.text.startswith("| Name | Amount |") for c in chunks)
    assert all(count_tokens(c.text) <= 120 for c in chunks)


def test_markdown_lists_tables_and_code():
    doc = parsers.parse_markdown("# T\n\n- one\n- two\n\n```\ncode here\n```\n")
    texts = [b.text for b in doc.blocks if b.kind == "text"]
    assert texts == ["- one\n- two", "code here"]
    assert doc.title == "T"


# Import ---------------------------------------------------------------------


def test_import_a_folder_end_to_end(engine_app, docs):
    app, client = engine_app
    collection = client.post("/v1/collections", json={"name": "Contracts"}).json()
    counts = client.post(
        "/v1/imports", json={"paths": [str(docs)], "collection_id": collection["id"]}
    ).json()
    assert counts == {
        "queued": 5,
        "unchanged": 0,
        "already_queued": 0,
        "unsupported": 1,
        "missing": 0,
    }
    status = client.get("/v1/imports").json()
    assert status["active"] and status["total"] == 5 and status["done"] == 0

    app.state.importer.drain()

    files = files_by_name(client)
    assert set(files) == {
        "lease.md",
        "notes.txt",
        "contract.docx",
        "report.pdf",
        "scanned-letter.pdf",
    }
    assert {f["status"] for f in files.values()} == {"ready"}
    assert files["report.pdf"]["page_count"] == 2
    assert files["scanned-letter.pdf"]["needs_ocr"] is True
    assert files["lease.md"]["collection_ids"] == [collection["id"]]
    status = client.get("/v1/imports").json()
    assert status == {**status, "active": False, "total": 5, "done": 5, "failed": 0}

    # The scanned letter was read with OCR, with boxes for highlighting.
    ocr = rows(
        app,
        "SELECT text, is_ocr, page_start, boxes FROM passages p JOIN files f"
        " ON f.id = p.file_id WHERE f.display_name = 'scanned-letter.pdf'",
    )
    assert ocr and all(r.is_ocr for r in ocr)
    joined = " ".join(r.text for r in ocr)
    assert "sixty days written notice" in joined
    assert ocr[0].page_start == 1 and json.loads(ocr[0].boxes)

    # Word headings become heading paths; PDF pages are kept.
    word = rows(
        app,
        "SELECT heading_path, kind FROM passages p JOIN files f ON f.id = p.file_id"
        " WHERE f.display_name = 'contract.docx'",
    )
    assert ("Service contract > Payment", "text") in [tuple(r) for r in word]
    assert any(r.kind == "table" for r in word)
    pdf_pages = rows(
        app,
        "SELECT page_start, page_end FROM passages p JOIN files f"
        " ON f.id = p.file_id WHERE f.display_name = 'report.pdf'",
    )
    assert min(r.page_start for r in pdf_pages) == 1
    assert max(r.page_end for r in pdf_pages) == 2

    # Every passage is in LanceDB once, and keyword and vector search both find it.
    embedder = app.state.importer.embedder
    name = table_name(embedder.model_id, embedder.dimension)
    total = rows(app, "SELECT COUNT(*) FROM passages")[0][0]
    store = app.state.importer.vectors
    assert store.count(name) == total
    hits = store.search_text(name, "sixty days notice")
    assert hits and "sixty days" in hits[0]["text"]
    hits = store.search_vector(name, embedder.embed(["office moved to Leeds"])[0])
    assert "Leeds" in hits[0]["text"]
    coll = client.get("/v1/collections").json()["collections"][0]
    assert coll["file_count"] == 5
    assert rows(app, "SELECT embedding_model_id FROM collections")[0][0] == embedder.model_id


def test_import_never_opens_a_network_connection(engine_app, docs, monkeypatch):
    app, client = engine_app
    real_connect = socket.socket.connect

    def guarded(sock, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost") and not str(host).startswith("/"):
            raise AssertionError(f"Import tried to reach {address}")
        return real_connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    client.post("/v1/imports", json={"paths": [str(docs)]})
    app.state.importer.drain()
    assert {f["status"] for f in files_by_name(client).values()} == {"ready"}


def test_reimport_skips_unchanged_and_replaces_changed(engine_app, docs):
    app, client = engine_app
    client.post("/v1/imports", json={"paths": [str(docs)]})
    app.state.importer.drain()
    before = rows(app, "SELECT id FROM passages")

    again = client.post("/v1/imports", json={"paths": [str(docs)]}).json()
    assert again["unchanged"] == 5 and again["queued"] == 0

    # Touched but not changed: hashed again, then skipped without new passages.
    notes = docs / "notes.txt"
    later = time.time() + 5
    os.utime(notes, (later, later))
    assert client.post("/v1/imports", json={"paths": [str(notes)]}).json()["queued"] == 1
    app.state.importer.drain()
    assert rows(app, "SELECT id FROM passages") == before

    # Changed: the new text replaces the old passages everywhere.
    notes.write_text("The boiler was replaced in November.", encoding="utf-8")
    os.utime(notes, (later + 5, later + 5))
    client.post("/v1/imports", json={"paths": [str(notes)]})
    app.state.importer.drain()
    texts = [
        r.text
        for r in rows(
            app,
            "SELECT p.text FROM passages p JOIN files f"
            " ON f.id = p.file_id WHERE f.display_name = 'notes.txt'",
        )
    ]
    assert texts == ["The boiler was replaced in November."]
    embedder = app.state.importer.embedder
    name = table_name(embedder.model_id, embedder.dimension)
    hits = app.state.importer.vectors.search_text(name, "serviced March")
    assert not any("serviced" in h["text"] for h in hits)


def test_files_wait_for_the_search_model(settings, docs):
    app, client = make_client(settings, None)
    with client:
        client.post("/v1/imports", json={"paths": [str(docs / "lease.md")]})
        app.state.importer.drain()
        status = client.get("/v1/imports").json()
        assert status["waiting_for"] == "embedding_model" and status["waiting_files"] == 1
        assert files_by_name(client)["lease.md"]["status"] == "embedding"
        assert rows(app, "SELECT COUNT(*) FROM passages")[0][0] == 0

        app.state.importer.set_embedder(HashEmbedder())
        app.state.importer.drain()
        assert files_by_name(client)["lease.md"]["status"] == "ready"
        assert client.get("/v1/imports").json()["waiting_for"] is None


def test_failed_files_show_a_reason_and_can_be_retried(engine_app, tmp_path):
    app, client = engine_app
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 this is not really a pdf")
    client.post("/v1/imports", json={"paths": [str(broken)]})
    app.state.importer.drain()
    failed = files_by_name(client)["broken.pdf"]
    assert failed["status"] == "failed"
    assert failed["error_step"] == "parse"
    assert "damaged" in failed["error_message"]
    assert client.get("/v1/imports").json()["failed"] == 1

    text_pdf(broken, [["Fixed now, with enough words to count as text."]])
    assert client.post(f"/v1/files/{failed['id']}/retry").status_code == 202
    app.state.importer.drain()
    assert files_by_name(client)["broken.pdf"]["status"] == "ready"


def test_scanned_file_with_ocr_off(engine_app, docs):
    app, client = engine_app
    client.put("/v1/settings/ocr", json={"value": False})
    client.post("/v1/imports", json={"paths": [str(docs / "nested" / "scanned-letter.pdf")]})
    app.state.importer.drain()
    letter = files_by_name(client)["scanned-letter.pdf"]
    assert letter["status"] == "failed"
    assert letter["error_message"] == "This file is scanned, and OCR is off in Settings"


def test_missing_paths_and_unknown_collection(engine_app, tmp_path):
    _app, client = engine_app
    counts = client.post("/v1/imports", json={"paths": [str(tmp_path / "nope.pdf"), "relative.md"]})
    assert counts.json()["missing"] == 2
    r = client.post("/v1/imports", json={"paths": [str(tmp_path)], "collection_id": "x"})
    assert r.status_code == 404


def test_delete_collection_removes_only_its_own_files(engine_app, docs):
    app, client = engine_app
    a = client.post("/v1/collections", json={"name": "A"}).json()
    b = client.post("/v1/collections", json={"name": "B"}).json()
    client.post(
        "/v1/imports",
        json={"paths": [str(docs / "lease.md"), str(docs / "notes.txt")], "collection_id": a["id"]},
    )
    client.post("/v1/imports", json={"paths": [str(docs / "notes.txt")], "collection_id": b["id"]})
    app.state.importer.drain()
    before = files_by_name(client)
    lease, notes = before["lease.md"]["id"], before["notes.txt"]["id"]
    lease_passage = rows(app, "SELECT id FROM passages WHERE file_id = :f", f=lease)[0][0]
    notes_passage = rows(app, "SELECT id FROM passages WHERE file_id = :f", f=notes)[0][0]

    def chat(chat_id, scope, cites=None):
        with app.state.db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO chats (id, title, scope, created_at, updated_at)"
                    " VALUES (:id, :id, :scope, 0, 0)"
                ),
                {"id": chat_id, "scope": json.dumps(scope)},
            )
            conn.execute(
                text(
                    "INSERT INTO messages (id, chat_id, role, content, created_at)"
                    " VALUES (:m, :id, 'assistant', 'The rent is due monthly [1]', 0)"
                ),
                {"m": f"m-{chat_id}", "id": chat_id},
            )
            if cites:
                passage, file_id = cites
                conn.execute(
                    text(
                        "INSERT INTO message_citations (message_id, number, passage_id, file_id)"
                        " VALUES (:m, 1, :p, :f)"
                    ),
                    {"m": f"m-{chat_id}", "p": passage, "f": file_id},
                )

    chat("about-a", {"type": "collection", "id": a["id"]})
    chat("picked-lease", {"type": "files", "ids": [lease]})
    chat("cites-lease", {"type": "all"}, cites=(lease_passage, lease))
    chat("about-b", {"type": "collection", "id": b["id"]})
    chat("cites-notes", {"type": "all"}, cites=(notes_passage, notes))

    preview = client.get(f"/v1/collections/{a['id']}/delete-preview").json()
    assert preview == {"files": 1, "files_kept": 1, "chats": 3}
    assert client.get("/v1/collections/nope/delete-preview").status_code == 404

    assert client.delete(f"/v1/collections/{a['id']}").status_code == 204

    files = files_by_name(client)
    assert set(files) == {"notes.txt"}
    assert files["notes.txt"]["collection_ids"] == [b["id"]]
    left = {r[0] for r in rows(app, "SELECT id FROM chats")}
    assert left == {"about-b", "cites-notes"}
    assert rows(app, "SELECT COUNT(*) FROM messages")[0][0] == 2
    assert rows(app, "SELECT COUNT(*) FROM messages_fts")[0][0] == 2
    assert [c["id"] for c in client.get("/v1/chats", params={"q": "about"}).json()["chats"]] == [
        "about-b"
    ]
    embedder = app.state.importer.embedder
    name = table_name(embedder.model_id, embedder.dimension)
    store = app.state.importer.vectors
    assert store.search_text(name, "landlord Oak Lane Homes") == [] or all(
        h["file_id"] == files["notes.txt"]["id"] for h in store.search_text(name, "landlord")
    )
    assert store.count(name) == rows(app, "SELECT COUNT(*) FROM passages")[0][0]
    table = store._db.open_table(name).to_arrow().to_pylist()
    assert {tuple(r["collection_ids"]) for r in table} == {(b["id"],)}


def test_remove_one_file(engine_app, docs):
    app, client = engine_app
    client.post("/v1/imports", json={"paths": [str(docs / "lease.md")]})
    app.state.importer.drain()
    file_id = files_by_name(client)["lease.md"]["id"]
    assert client.delete(f"/v1/files/{file_id}").status_code == 204
    assert client.get("/v1/files").json() == {"files": [], "total": 0}
    assert (docs / "lease.md").exists()
    assert client.delete(f"/v1/files/{file_id}").status_code == 404


def test_pause_stops_the_queue(engine_app, docs):
    app, client = engine_app
    assert client.post("/v1/imports/pause").json()["paused"] is True
    client.post("/v1/imports", json={"paths": [str(docs / "lease.md")]})
    assert app.state.importer.drain() == 0
    assert files_by_name(client)["lease.md"]["status"] == "queued"
    client.post("/v1/imports/resume")
    app.state.importer.drain()
    assert files_by_name(client)["lease.md"]["status"] == "ready"


def test_running_jobs_resume_after_a_restart(settings, docs):
    app, client = make_client(settings, HashEmbedder())
    with client:
        client.post("/v1/imports", json={"paths": [str(docs / "lease.md")]})
        importer = app.state.importer
        job = importer._claim()  # the engine stopped while this job ran
        importer._set_file(job.target_id, status="parsing")
    app2, client2 = make_client(settings, HashEmbedder())
    with client2:
        assert client2.get("/v1/imports").json()["active"] is True
        app2.state.importer.drain()
        assert files_by_name(client2)["lease.md"]["status"] == "ready"


def test_worker_thread_imports_in_the_background(settings, docs):
    app = create_app(settings, embedder=HashEmbedder(), start_worker=True)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        client.post("/v1/imports", json={"paths": [str(docs / "lease.md")]})
        deadline = time.time() + 30
        while time.time() < deadline:
            if files_by_name(client)["lease.md"]["status"] == "ready":
                break
            time.sleep(0.1)
        assert files_by_name(client)["lease.md"]["status"] == "ready"
