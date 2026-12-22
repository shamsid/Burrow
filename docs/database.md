# Database

Burrow keeps everything in one data folder on the user's computer: SQLite for metadata and chats, LanceDB for passages and their vectors, and plain files for parsed documents and models. SQLite is the source of truth; the LanceDB tables can always be rebuilt from it and the original files.

The tables are created by the numbered migrations in `engine/src/burrow_engine/storage/migrations/`. Feature IDs refer to the [feature list](architecture.md#feature-list).

## Data folder

```
<data>/
  app.db              SQLite metadata and chats (WAL mode)
  lance/              LanceDB tables
  files/parsed/       Parsed document and passages per file, to re-chunk without re-parsing
  models/             Downloaded model files: GGUF files and MLX folders, plus Docling's layout models when present
  logs/               burrow.log (the activity log) and one log per model server
  backups/            Copy of app.db before each migration, last 3 kept
```

The user's original documents are never copied into the data folder: `files.path` points at them. Where the folder lives is in the [developer guide](developing.md#where-burrow-keeps-its-data).

## SQLite tables

IDs are UUIDv7 stored as TEXT, so they sort by creation time. Times are INTEGER Unix milliseconds. JSON columns are TEXT checked with `json_valid`. Foreign keys are on, with `ON DELETE CASCADE` from collections and files downward.

**collections** (M1-05, M1-20)

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | |
| name | TEXT NOT NULL UNIQUE | Shown in the library |
| description | TEXT | |
| embedding_model_id | TEXT FK models | Model the vectors were built with |
| embedding_dim | INTEGER | |
| chunk_size, chunk_overlap | INTEGER | 512 and 64 tokens |
| created_at, updated_at | INTEGER | |

**files** (M1-01 to M1-03)

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | |
| path | TEXT NOT NULL UNIQUE | Absolute path to the user's original |
| display_name, mime_type | TEXT | |
| size_bytes, modified_at | INTEGER | From the file system |
| content_hash | TEXT | BLAKE3 of the bytes (M1-02) |
| status | TEXT | queued, parsing, ocr, chunking, embedding, ready, failed |
| error_step, error_message | TEXT | Shown when the status is failed |
| page_count | INTEGER | |
| needs_ocr | INTEGER (0/1) | True when any page had no text layer (M1-03) |
| title, author, doc_date | TEXT | From file metadata |
| source_kind | TEXT | `local` |
| created_at, indexed_at | INTEGER | |

**collection_files** (M1-05): `collection_id`, `file_id`, `added_at`, with the primary key on both IDs. A file can sit in several collections but is parsed and embedded once.

**passages** (M1-04, M1-08)

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | Same ID as the LanceDB row |
| file_id | TEXT FK files | |
| ordinal | INTEGER | Order within the file |
| kind | TEXT | text, table, figure, transcript |
| text | TEXT NOT NULL | What a citation shows |
| token_count | INTEGER | |
| heading_path | TEXT | For example "Part 2 > 2.3 Termination" |
| page_start, page_end | INTEGER | |
| boxes | TEXT (JSON) | Positions on the page, when the parser gives them |
| is_ocr | INTEGER (0/1) | |
| created_at | INTEGER | |

**jobs** (M1-01, M1-02, M1-12): one row per import or model download.

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | |
| kind | TEXT | For example `ingest_file`, `download_model` |
| target_id | TEXT | File or model ID |
| step | TEXT | Last finished step, so work resumes after a crash |
| status | TEXT | queued, running, done, failed, cancelled |
| attempts, priority | INTEGER | |
| payload | TEXT (JSON) | |
| error | TEXT | |
| run_after, started_at, finished_at | INTEGER | |

**chats** (M1-16, M1-17)

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | |
| title | TEXT | From the first question, editable |
| scope | TEXT (JSON) | All files, a collection, or picked files |
| whole_document | INTEGER (0/1) | M1-09 |
| model_id | TEXT FK models | |
| created_at, updated_at | INTEGER | |

**messages** (M1-10, M1-11, M1-16)

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | |
| chat_id | TEXT FK chats | |
| parent_id | TEXT FK messages | Always null for now |
| role | TEXT | user, assistant, system, tool |
| content | TEXT | Markdown |
| model_id | TEXT | Model that wrote it |
| not_found | INTEGER (0/1) | The "not found in your documents" answer |
| passages_dropped | INTEGER | For the warning under the answer |
| tokens_in, tokens_out, latency_ms | INTEGER | |
| created_at | INTEGER | |

**message_citations** (M1-08): `message_id`, `number` (the [n] shown), `passage_id`, `file_id`, `page`, `rerank_score`, with the primary key on `message_id, number`. It stores IDs, not copies of text.

**messages_fts** (M1-17): an FTS5 table over message content and chat title, kept in step by triggers when a message is added, changed or deleted, or a chat is renamed.

**models** (M1-12 to M1-15)

| Field | Type | Notes |
| --- | --- | --- |
| id | TEXT PK | Catalogue key |
| name | TEXT | |
| role | TEXT | chat, embedding or reranker (the check also accepts vision and speech) |
| source | TEXT | `catalogue` |
| path | TEXT | A GGUF file, or an MLX folder on Apple silicon |
| sha256 | TEXT | Checked after download |
| size_bytes, downloaded_bytes | INTEGER | For resumable downloads |
| context_length, memory_needed_mb | INTEGER | Used by the hardware check |
| fit_label | TEXT | runs_well, runs_slowly, too_large |
| status | TEXT | available, downloading, ready, failed |
| added_at | INTEGER | |

**settings**: `key`, `value` (JSON), `updated_at`. The keys are `offline_mode` (on by default), `share_usage_data` (off, and sends nothing), `ocr`, `new_chat_scope`, `theme` and `chat_model_id`.

**consents** (M1-19): `id`, `purpose` (`model_download`, `update_check`; the check also accepts `cloud_model`, `web_search` and `connector`), `provider`, `granted_at`, `revoked_at`. The network gate reads this table.

**network_log** (M1-18): `id`, `purpose`, `host`, `bytes_out`, `allowed` (0/1), `at`. Every request that would leave the computer, allowed or blocked.

**schema_migrations**: the version, name, time and checksum of each migration that ran. The engine refuses to start if an applied migration's checksum changed.

## LanceDB table

One table per embedding model, named `passages_<model>_<dim>`, holds every passage once. Collections are a list column used as a filter, so a file in two collections is stored once.

| Column | Arrow type | Notes |
| --- | --- | --- |
| id | string | Same as `passages.id` |
| file_id | string | Filter and delete key |
| collection_ids | list of string | Filter for a chat's scope (M1-05) |
| vector | fixed-size list of float32 | The embedding (M1-15) |
| text | string | Embedded and full-text indexed |
| heading_path | string | Also searched, so section titles help matching |
| kind | string | text, table, figure, transcript |
| page_start | int32 | |
| doc_date | date32, nullable | Always empty for now |
| file_type | string | The file's extension |
| acl_key | string, nullable | Always empty for now |

A full-text index on `text` serves BM25 search and is rebuilt when the import queue empties. Hybrid queries merge the full-text and vector results by reciprocal rank fusion before the reranker runs.

## Migrations

- Each migration is a numbered SQL file. Add a new file; never edit one that has shipped, because its checksum is recorded.
- Migrations run at start-up. Before the first migration on an existing database, the engine copies `app.db` to `backups/`.
- SQLite can't change a CHECK constraint, so a migration that needs one rebuilds the table, as `0002_network_notices.sql` does.

## Deletion

| What is deleted | What happens |
| --- | --- |
| A file | Its passages leave SQLite and LanceDB; the original on disk is left alone |
| A collection (M1-20) | The files only in that collection go with their passages, vectors and cached files, and so does every chat that searched or cites them. Files also in another collection stay |
| A chat | Its messages, citations and search rows go at once |
| Everything | Quit Burrow and delete the data folder |
