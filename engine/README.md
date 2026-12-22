# Engine

Burrow's local service, in Python 3.12 with FastAPI. The desktop shell starts it
as a sidecar; it listens on 127.0.0.1 only and every route except `/health`
needs the per-session token the shell generates.

## Run it on its own

```bash
cd engine
python -m pip install -e ".[dev]"
BURROW_TOKEN=dev-token burrow-engine --port 8765 --data-dir ./.burrow-data
```

It prints one line, `{"event": "ready", "port": 8765}`, once it is listening.

```bash
curl http://127.0.0.1:8765/health
curl -H "Authorization: Bearer dev-token" http://127.0.0.1:8765/v1/system
```

## Test

```bash
python -m pytest
ruff check src tests
```

## Layout

| Path | What it holds |
| --- | --- |
| `src/burrow_engine/main.py` | Entry point the shell runs: picks a free port, prints `ready` |
| `src/burrow_engine/app.py` | App factory: data folders, migrations, middleware, routes |
| `src/burrow_engine/api/security.py` | Loopback Host check and bearer token |
| `src/burrow_engine/api/routes.py` | `/health`, `/v1/system`, `/v1/collections` (with a delete preview), `/v1/settings` |
| `src/burrow_engine/api/models.py` | `/v1/models`: the graded catalogue, download, pause, retry, use, remove, restart a server |
| `src/burrow_engine/api/imports.py` | `/v1/imports` (add paths, progress, pause, resume) and `/v1/files` (list, retry, remove) |
| `src/burrow_engine/api/search.py` | `/v1/search`: the passages that answer a question, within a scope |
| `src/burrow_engine/search/` | Hybrid keyword and vector search, fusion, reranking and the not-found check |
| `src/burrow_engine/api/chats.py` | `/v1/chats`: the chat store, history search (`?q=`), streamed answers, stop, and `/v1/passages/{id}/context` for the source viewer |
| `src/burrow_engine/api/network.py` | `/v1/network`: what can leave this computer, consents to each notice, recent connections |
| `src/burrow_engine/chat/` | Answers with citations: whole-document mode, fitting passages and history, checking `[n]` markers; history search (`history.py`) |
| `src/burrow_engine/ingest/` | File import: parsers, OCR, chunker, embedding client, LanceDB store and the job queue |
| `src/burrow_engine/storage/` | SQLite connection and numbered migrations with checksums and backups |
| `src/burrow_engine/hardware.py` | Memory, chip and disk check; Runs well, Runs slowly or Too large |
| `src/burrow_engine/catalogue.json` | Models offered, with their files, sizes and hashes per format (GGUF, MLX) |
| `src/burrow_engine/models/` | Model manager: resumable downloads, the local model servers, the reranking and chat clients |
| `src/burrow_engine/network.py` | The network gate: offline mode, the hosts each purpose may reach, its notice and consent, and the connection log |

## File import

The screens send paths, never file bytes. `POST /v1/imports` with
`{"paths": [...], "collection_id": "..."}` queues every PDF, Word (.docx),
Markdown and TXT file under those paths (hidden files are skipped), and one
worker thread runs each file through four steps, recorded in `jobs.step` so a
crash or quit resumes where it stopped:

1. **Fingerprint:** BLAKE3 of the bytes. An unchanged file stops here (M1-02).
2. **Parse:** Markdown and TXT are read directly; Word goes through Docling.
   PDFs go through Docling's layout pipeline when its models are in
   `<data>/models/docling`, otherwise through the pdfium text layer. Pages with
   no text layer are read with RapidOCR, whose models ship inside the package,
   so OCR works offline (M1-03). OCR can be switched off in Settings.
3. **Chunk:** split by headings and sections, then to 512 tokens with a
   64-token overlap of whole sentences; tables keep their header (M1-04).
4. **Embed:** vectors from the local embedding server, written to LanceDB
   (`passages_<model>_<dim>`) and to the `passages` table; the full-text index is
   rebuilt when the queue empties (M1-15).

The embedding server comes from the model manager (below). To use one you
run yourself instead, set `BURROW_EMBED_URL` (and `BURROW_EMBED_MODEL`):

```bash
BURROW_EMBED_URL=http://127.0.0.1:8090 BURROW_EMBED_MODEL=qwen3-embedding-0.6b \
BURROW_TOKEN=dev-token burrow-engine --port 8765
```

Without an embedder, files are read and split, then wait with the status
`embedding`, and `GET /v1/imports` reports `"waiting_for": "embedding_model"`.
They carry on by themselves once the embedding server is up.

The engine sets Hugging Face's offline switches at start, so nothing in the
import path downloads models on its own; a test blocks every non-loopback
connection during a full import to check this.

## Models

`catalogue.json` lists four models from Hugging Face: Qwen 3.5 9B and 4B for
chat (GGUF Q4_K_M, plus MLX 4-bit for Apple silicon), and the built-in
Qwen3-Embedding-0.6B and Qwen3-Reranker-0.6B (GGUF Q8_0). Each file has its
size and SHA-256 (small MLX files: their git blob id). `GET /v1/models` grades
them for this computer with the format it will use, the download size, the
memory estimate and Runs well, Runs slowly or Too large (M1-13).

**Downloads (M1-12).** `POST /v1/models/<id>/download` queues a
`download_model` job; for a chat model it queues the two search models first.
Files go to `<data>/models/<id>/<format>/<name>.part`, continue with an HTTP
Range request after a pause, a quit or a lost connection, and are hashed before
they are renamed into place. A lost connection keeps the job queued and retries
on its own (`status: "waiting"`); `POST /v1/models/retry` retries now. A wrong
hash deletes the file and tries once more, then fails with a reason. A Too
large model needs `{"confirm_too_large": true}`. The first chat model to finish
becomes the one in use.

**Network gate.** Downloads are the only traffic, and they go through
`network.py`: refused while offline mode is on (the default, and switching it
on pauses a running download), https only, and only to `huggingface.co` and
`hf.co` hosts, redirects included. The first download also needs the
person's consent after seeing the notice (see Privacy below).

**Model servers (M1-14, M1-15).** One `llama-server` per role on 127.0.0.1, a
random port and a random API key:

- embedding: `--embedding --pooling last`, started with the engine once
  downloaded; the import queue uses it straight away.
- reranker: `--rerank`, also started with the engine; `HttpReranker` calls
  `/v1/rerank` for search.
- chat: `-c <context> --jinja`, started on first use and stopped after 10 idle
  minutes. On Apple silicon with `mlx-lm` installed (`pip install -e ".[mlx]"`)
  chat runs on `mlx_lm.server` (through `burrow-engine mlx-server`), falling back
  to llama.cpp on Metal when a GGUF copy is there.

The engine finds `llama-server` in `BURROW_LLAMA_SERVER`, then `BURROW_BIN_DIR`
(set by the desktop shell to the app's own folder), then next to a frozen
engine, then on `PATH`. Server logs go to `<data>/logs/<role>-server.log`. A
server that exits shows as `crashed` until `POST /v1/models/servers/<role>/restart`.

The tests use a stand-in `llama-server` and a local file server
(`tests/model_fakes.py`), so they need neither the real binary nor the internet.

## Search

`POST /v1/search` with `{"query": "...", "collection_id": "..."}` (or
`"file_ids": [...]`, or neither for every file) returns the passages that
answer the question, best first. Each result carries its file, page range,
heading path, whether it came from OCR, and the reranker's score. Chat
builds its prompt from the same search.

1. **Scope (M1-05).** The collection or picked files become a LanceDB filter
   applied before ranking, so nothing outside the scope is ever a candidate.
   An unknown collection or file is a 404.
2. **Hybrid search (M1-06).** BM25 full-text search on the question's words
   and vector search on its embedding each keep their top 50; reciprocal rank
   fusion (k = 60) merges them. Quotes and query operators are stripped from
   the keyword side, so codes like `INV-2024-0042` and `7(b)` still match.
3. **Rerank (M1-07).** The merged top 50 go to the reranking server; scores
   are read as 0 to 1 (raw logits go through a sigmoid) and the best 8 at or
   above 0.25 are kept.
4. **Not found (M1-10).** When nothing reaches 0.25, `found` is false,
   `results` is empty and `related` holds the 3 nearest passages.

Search keeps working while a model is missing, and says so in `notes`: with
no embedding server it is keyword only (`search_model_not_running`), and with
no reranker the fused order is used (`reranker_not_running`). A reranker whose
model isn't downloaded, or whose server already failed, is skipped rather than
waited for. The 0.25 threshold is a starting point until it is tuned on the
test set with the real Qwen3 reranker.

## Chat

A chat keeps its scope (all files, a collection or picked files) and whether
it reads whole documents. `POST /v1/chats` makes one; `GET`, `PATCH` and
`DELETE /v1/chats/{id}` read, rename, rescope and remove it; `GET /v1/chats`
lists them, most recent first.

`POST /v1/chats/{id}/messages` with `{"content": "..."}` answers as
Server-Sent Events: `status` (searching, starting the model), `sources` (how
many passages and files, and how many were left out), `token` (the answer as
it's written), then `done` with the saved message and its citations, or
`error` with a code such as `chat_model_not_running`. `POST
/v1/chats/{id}/stop` ends the answer and keeps what was written; so does
closing the stream. One answer runs per chat at a time (a second is a 409).

1. **Whole document (M1-09).** With it on and at most 10 files in scope, every
   passage goes in reading order when it all fits. When it doesn't, `sources`
   notes `whole_document_too_long` with the file names, and the answer uses
   search instead.
2. **Not found (M1-10).** When search finds nothing relevant, the answer is
   "I couldn't find this in your documents, so I won't guess." with the
   nearest passages as citations, and the model isn't asked.
3. **Fit (M1-11).** Token counts come from the model's own `/tokenize` (or an
   estimate on MLX). A quarter of the context, 256 to 1024 tokens, is kept
   for the answer. Passages go in by rank until the next doesn't fit; the rest
   are counted in `passages_dropped`. The last three questions and answers
   fill what room is left, newest first.
4. **Citations (M1-08).** The model is asked to cite `[n]` after each claim.
   Markers that name no source are removed and the rest renumbered by first
   use, so each number opens a real passage. Messages store passage ids, not
   copies; a reasoning model's `<think>` block is never shown.

`GET /v1/passages/{id}/context` gives the source viewer the cited passage in
place: the passages on its page(s), or two either side in files without pages.
The chat model starts on first use (M1-14) and a long answer keeps it awake.

**History search (M1-17).** `GET /v1/chats?q=words` searches every question,
answer and chat title through the `messages_fts` index. Each word must match,
as a word or the start of one; quotes and FTS operators are taken as plain
text. Each chat comes once, best match first (at most 50), with `match`: the
best message's id and role, how many of its messages matched, and a snippet as
`[{"text", "match"}]` parts. Renaming or deleting a chat updates the index. A
search across 1,000 chats is tested to answer in under a second.

## Privacy

**Offline mode, no telemetry (M1-18).** Offline mode is on by default and
blocks every outgoing request at the network gate. The engine has no
telemetry; `share_usage_data` is stored, off, and sends nothing. A test runs
import, a chat answer and history search with every connection and name
lookup beyond this computer refused, and checks none was tried.

**Notice before anything leaves (M1-19).** Each outgoing purpose has a notice:
where it goes, the hosts, and what it sends. In milestone 1 the purposes are
`model_download` and, in release builds, `update_check` (below). Until the person allows
it, `POST /v1/models/{id}/download` answers 409 with `code: "notice_needed"`
and the notice, and nothing is queued. `POST /v1/network/consents/{purpose}`
records the consent in `consents` (migration `0002`); `DELETE` takes it back.
Every request that would leave the computer, allowed or blocked, goes in
`network_log`; `GET /v1/network` returns offline mode, each purpose with
`allowed_since`, and the latest 20 connections.

**Update checks (M1-23).** The desktop shell owns the updater; the engine
owns the gate. The shell passes the host names of the update feed it was built
with in `BURROW_UPDATE_HOSTS`, and only then does the `update_check` purpose
exist. Before fetching the feed, and again before downloading an update, the
screens call `POST /v1/updates/permission` with the address. It answers
`{"allowed": true}` or `{"allowed": false, "reason": ...}`, where the reason is
`offline_mode`, `notice_needed` (with the notice), `host_not_allowed` or
`not_set_up`, and logs the attempt like any other.

**Delete a collection (M1-20).** `DELETE /v1/collections/{id}` removes the
files only in that collection, with their passages, vectors and previews, and
every chat that searched the collection, searched any removed file, or cites
one, since those answers quote the removed text. Their messages and full-text
rows go with them. `GET /v1/collections/{id}/delete-preview` counts the files
removed, the files kept (also in another collection) and the chats removed.

**Local API locked to the machine (M1-21).** The engine binds 127.0.0.1,
refuses a Host header that isn't a loopback name (421), and needs the shell's
per-session token on every route but `/health` (401). See `api/security.py`.
