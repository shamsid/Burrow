# Architecture

Burrow is three programs on the user's computer. One Python engine does all document work; the screens and the desktop shell only talk to it. Feature IDs such as M1-04 are listed at the end, under [Feature list](#feature-list).

## Components

The engine is the only component that touches document content, so privacy checks live in one place.

| Component | Folder | Language | Main libraries | Owns |
| --- | --- | --- | --- | --- |
| Desktop shell | `apps/desktop` | Rust (thin) | Tauri 2, the dialog and updater plugins | The window, starting and stopping the engine, file dialogs and drops, installing updates |
| Screens | `packages/ui` | TypeScript | React, Vite, TanStack Query | Every screen: chat, citations viewer, library, models, settings |
| Engine | `engine` | Python 3.12 to 3.14 | FastAPI, Uvicorn, Docling, RapidOCR, LanceDB, SQLite | Import, parsing, OCR, chunking, search, reranking, prompts, chat storage, the job queue, model downloads, the network gate |
| Model servers | started by the engine | C++ (llama.cpp); MLX on Apple silicon | `llama-server`, `mlx_lm.server` | Chat, embeddings and reranking on local hardware, each over HTTP |

## How the parts talk

Everything talks over HTTP on 127.0.0.1, with a random token per session. Nothing listens on the network.

| From | To | Protocol | Auth | Used for |
| --- | --- | --- | --- | --- |
| Screens | Desktop shell | Tauri commands | Tauri capability permissions | The engine's address and token, file dialogs, update checks and installs |
| Screens | Engine | HTTP JSON, with Server-Sent Events for streamed answers | Bearer token from the shell | Every product action: import, search, chat, models, settings |
| Engine | Model servers | OpenAI-compatible HTTP (`/v1/chat/completions`, `/v1/embeddings`) and `/v1/rerank` | A random API key per server | Answers, embeddings, reranking |
| Engine | Hugging Face | HTTPS through the network gate | None | Model downloads, only after the person allows them |
| Desktop shell | Update feed | HTTPS, only after the engine's gate allows it | Signed update files | Update checks and downloads in release builds |

**Start-up**

1. The shell makes a random 256-bit session token and starts the engine sidecar with `--data-dir <app data folder>` and the token in `BURROW_TOKEN`.
2. The engine opens its databases, runs pending migrations, binds 127.0.0.1 on a free port and prints `{"event": "ready", "port": N}`.
3. The screens call the shell's `engine_info` command for the port and token, then call the engine directly.
4. The engine starts the embedding and reranking servers once their models are downloaded. The chat server starts on first use and stops after 10 idle minutes.
5. The engine stops when the app exits.

llama.cpp's server loads one model per process and needs `--embedding` or `--rerank` for those roles, so the engine runs one process per role.

## Import pipeline

The screens send file paths, never file bytes. `POST /v1/imports` queues every PDF, Word (.docx), Markdown and TXT file under the given paths, and one worker runs each file through four steps. Each finished step is saved in `jobs.step`, so a crash or quit resumes where it stopped.

1. **Fingerprint (M1-02).** BLAKE3 of the bytes. An unchanged file stops here; a changed file replaces its old passages.
2. **Parse (M1-01, M1-03).** Markdown and TXT are read directly; Word goes through Docling. PDFs go through Docling's layout pipeline when its models are present, otherwise through the pdfium text layer. Pages with no text layer are read with RapidOCR, whose models ship inside the package, so OCR works offline. OCR can be switched off in Settings.
3. **Chunk (M1-04).** Split by headings and sections, then to 512 tokens with a 64-token overlap of whole sentences. Tables keep their header. Each passage keeps its heading path and pages.
4. **Embed (M1-15).** Vectors from the local embedding server are written to LanceDB and the passage rows to SQLite. The full-text index is rebuilt when the queue empties.

A file that fails is marked Failed with the step and reason, and the queue moves on. Without an embedding model, files are read and split, then wait until the embedding server is up.

## Search and answer pipeline

Every question runs the same path, and every number in an answer points at a stored passage.

1. **Scope (M1-05).** The chat's scope (all files, a collection, or picked files) becomes a LanceDB filter applied before ranking, so nothing outside the scope is ever a candidate.
2. **Whole document (M1-09).** With the switch on and at most 10 files in scope, every passage goes to the model in reading order when it all fits. When it doesn't, the answer says so and uses search instead.
3. **Hybrid search (M1-06).** BM25 full-text search and vector search each keep their top 50, merged by reciprocal rank fusion (k = 60). Quotes and query operators are stripped from the keyword side, so codes like `INV-2024-0042` still match.
4. **Rerank (M1-07).** The merged top 50 go to the reranking server. The best 8 scoring 0.25 or more are kept.
5. **Not found (M1-10).** When nothing reaches 0.25, the answer is "I couldn't find this in your documents, so I won't guess." with the nearest passages offered as possibly related, and the model isn't asked.
6. **Fit (M1-11).** Tokens are counted with the chat model's own tokenizer. A quarter of the context, 256 to 1,024 tokens, is kept for the answer. Passages go in by rank until the next one doesn't fit, and the rest are counted so the screen can say how many were left out. The last three questions and answers fill the room that is left.
7. **Generate (M1-16).** The chat server streams tokens, and the engine forwards them as Server-Sent Events. Stop ends the answer and keeps what was written.
8. **Check citations (M1-08).** The model cites `[n]` after each claim. Markers that name no source are removed and the rest renumbered, so each number opens a real passage. Messages store passage IDs, not copies of text.

Search keeps working while a model is missing and says so: keyword only without the embedding server, fused order without the reranker.

## Offline and privacy design

All outgoing traffic from the engine goes through one network gate, `engine/src/burrow_engine/network.py`, so offline mode and the notices are enforced in one place.

- **Offline mode (M1-18).** On by default. While it is on, the gate refuses every outgoing request. There is no telemetry; the usage-data setting is stored, off, and sends nothing.
- **Notice before anything leaves (M1-19).** Each outgoing purpose has a notice naming where it goes and what it sends. In this milestone the purposes are model downloads and, in release builds, update checks. Nothing goes out until the person allows that purpose, and they can take it back in Settings.
- **Allowed hosts.** Downloads go over HTTPS to `huggingface.co` and `hf.co` only, redirects included. Update checks go only to the hosts of the feed the app was built with.
- **Connection log.** Every request that would leave the computer, allowed or blocked, is written to `network_log` and shown in Settings.
- **Delete a collection (M1-20).** Removes the files only in that collection, with their passages, vectors and previews, and every chat that searched or cites them.
- **Local only (M1-21).** The engine binds 127.0.0.1, refuses a Host header that isn't a loopback name, and needs the session token on every route but `/health`.
- **The activity log** in `logs/burrow.log` records what the engine does and never holds the words of questions, answers, documents or searches.

## Models

Every model, wherever it runs, is reached through the same OpenAI-compatible client.

- **Catalogue (M1-12).** `engine/src/burrow_engine/catalogue.json` lists the models offered, with each file's size and SHA-256 per format (GGUF, plus MLX for chat on Apple silicon). Downloads resume with HTTP range requests and are checked against the hash before use.
- **Hardware check (M1-13).** The engine reads memory, chip and free disk, and labels each model Runs well, Runs slowly or Too large. A Too large model needs a confirmation.
- **Serving (M1-14, M1-15).** One `llama-server` per role on 127.0.0.1 with a random port and API key. On Apple silicon with `mlx-lm` installed, chat runs on `mlx_lm.server`, and falls back to llama.cpp on Metal when a GGUF copy is there. Embedding and reranking stay on llama.cpp.
- **Embedding model changes.** Each LanceDB table is named for its embedding model and dimension, so a new embedding model builds a new table.

## Packaging and updates

- **Engine build.** PyInstaller turns the engine into one program per target (`scripts/build-engine-sidecar.sh`), named with its Rust target triple as Tauri requires, and bundled as a sidecar.
- **Models are not bundled.** They download on first use.
- **Signing (M1-22).** macOS builds are signed and notarised; Windows builds are signed with Authenticode. The pipeline is in `.gitlab-ci.yml` and [releasing.md](releasing.md).
- **Installers.** macOS `.dmg`, a per-user Windows NSIS installer that needs no admin rights, and a Linux `.deb` for testing.
- **Updates (M1-23).** Tauri's updater with a signed feed. The app asks before the first check and before restarting, and offline mode stops every check. Database migrations run on the first start of a new version, after a backup copy of the database.

## Feature list

| ID | Feature |
| --- | --- |
| M1-01 | Add PDF, Word, Markdown and TXT files by dialog or drag and drop, with status and retry |
| M1-02 | Skip unchanged files, re-index changed ones |
| M1-03 | OCR for scanned pages |
| M1-04 | Split by headings and sections |
| M1-05 | Collections, and choosing what a chat searches |
| M1-06 | Hybrid keyword and vector search |
| M1-07 | Reranking of the top results |
| M1-08 | Citations that open the source at the right page |
| M1-09 | Whole-document mode |
| M1-10 | "Not found in your documents" answers |
| M1-11 | A warning when passages didn't fit |
| M1-12 | One-click download of tested models |
| M1-13 | Hardware check |
| M1-14 | Local model server: llama.cpp, and MLX on Apple silicon |
| M1-15 | Local embedding and reranking models |
| M1-16 | Streaming answers with Markdown, code and tables |
| M1-17 | Chat history with full-text search |
| M1-18 | Offline mode, no telemetry |
| M1-19 | A notice before anything leaves the computer |
| M1-20 | Delete a collection with its index and chats |
| M1-21 | Local API locked to the machine |
| M1-22 | Signed macOS and Windows installers |
| M1-23 | Automatic updates that ask first |
| M1-24 | No paywall or usage limit anywhere |

## Sources

- [LanceDB hybrid search](https://github.com/lancedb/lancedb/blob/main/docs/web/search/hybrid-search.mdx)
- [llama.cpp server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- [Tauri 2 sidecars](https://tauri.app/develop/sidecar/)
