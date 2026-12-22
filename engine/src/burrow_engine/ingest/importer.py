"""The import queue: register files, then run each one through the pipeline.

Steps, each recorded in ``jobs.step`` when it finishes:

1. fingerprint: BLAKE3 of the bytes; an unchanged file stops here (M1-02).
2. parse: Docling or the built-in readers, with OCR for scanned pages (M1-01, M1-03).
3. chunk: split by headings and sections (M1-04).
4. embed: vectors from the local embedding server, then LanceDB and SQLite (M1-15).

The parsed document and its passages are cached under ``files/parsed/`` so a
file that stopped after parsing isn't read again. One worker thread runs the
queue; user imports have a higher priority than background work.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import asdict
from pathlib import Path

from sqlalchemy import Engine, text

from burrow_engine.config import Settings
from burrow_engine.ids import now_ms, uuid7, uuid7_floor
from burrow_engine.ingest import parsers
from burrow_engine.ingest.blocks import Box, ParsedDocument
from burrow_engine.ingest.chunker import Chunk, chunk_document
from burrow_engine.ingest.embedder import Embedder, EmbeddingUnavailable
from burrow_engine.ingest.hashing import file_hash
from burrow_engine.ingest.vectors import VectorStore, table_name

log = logging.getLogger("burrow.import")

STEPS = ("fingerprint", "parse", "chunk", "embed")
STEP_STATUS = {
    "fingerprint": "parsing",
    "parse": "parsing",
    "chunk": "chunking",
    "embed": "embedding",
}
ACTIVE_STATUSES = ("queued", "parsing", "ocr", "chunking", "embedding")
MAX_ATTEMPTS = 3
USER_PRIORITY = 10
WAIT_FOR_EMBEDDER_MS = 30_000


class Importer:
    def __init__(
        self,
        settings: Settings,
        db: Engine,
        vectors: VectorStore,
        embedder: Embedder | None = None,
    ):
        self.settings = settings
        self.db = db
        self.vectors = vectors
        self.embedder = embedder
        self.paused = False
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._dirty_tables: set[str] = set()
        self._batch_floor: str | None = None
        self._recover()

    # Registering files ------------------------------------------------------

    def register(self, paths: list[str], collection_id: str | None = None) -> dict:
        counts = {"queued": 0, "unchanged": 0, "already_queued": 0, "unsupported": 0, "missing": 0}
        found: list[Path] = []
        for raw in paths:
            path = Path(raw).expanduser()
            if not path.is_absolute() or not path.exists():
                counts["missing"] += 1
            elif path.is_dir():
                for file in _walk(path):
                    if parsers.is_supported(file):
                        found.append(file)
                    else:
                        counts["unsupported"] += 1
            elif parsers.is_supported(path):
                found.append(path)
            else:
                counts["unsupported"] += 1

        now = now_ms()
        with self.db.begin() as conn:
            if collection_id is not None:
                exists = conn.execute(
                    text("SELECT 1 FROM collections WHERE id = :id"), {"id": collection_id}
                ).first()
                if not exists:
                    raise KeyError(collection_id)
            if self._runnable_count(conn) == 0 and self._waiting_count(conn) == 0:
                self._batch_floor = uuid7_floor()
            relinked: list[str] = []
            for path in dict.fromkeys(p.resolve() for p in found):
                outcome, file_id = self._register_one(conn, path, collection_id, now)
                counts[outcome] += 1
                if outcome != "queued" and collection_id and file_id:
                    relinked.append(file_id)
        for file_id in relinked:
            self._sync_collections(file_id)
        self._wake.set()
        return counts

    def _register_one(self, conn, path: Path, collection_id: str | None, now: int):
        stat = path.stat()
        size, modified = stat.st_size, stat.st_mtime_ns // 1_000_000
        row = conn.execute(
            text("SELECT id, status, size_bytes, modified_at FROM files WHERE path = :p"),
            {"p": str(path)},
        ).first()
        if row is None:
            file_id = uuid7()
            conn.execute(
                text(
                    "INSERT INTO files (id, path, display_name, mime_type, size_bytes, modified_at,"
                    " status, created_at) VALUES (:id, :path, :name, :mime, :size, :mod,"
                    " 'queued', :now)"
                ),
                {
                    "id": file_id,
                    "path": str(path),
                    "name": path.name,
                    "mime": parsers.mime_type(path),
                    "size": size,
                    "mod": modified,
                    "now": now,
                },
            )
            outcome, prev_status = "queued", None
        else:
            file_id = row.id
            if row.status in ACTIVE_STATUSES:
                outcome = "already_queued"
            elif row.status == "ready" and row.size_bytes == size and row.modified_at == modified:
                outcome = "unchanged"
            else:
                outcome = "queued"
            prev_status = row.status
        if collection_id:
            conn.execute(
                text(
                    "INSERT OR IGNORE INTO collection_files (collection_id, file_id, added_at)"
                    " VALUES (:c, :f, :now)"
                ),
                {"c": collection_id, "f": file_id, "now": now},
            )
        if outcome == "queued":
            if row is not None:
                conn.execute(
                    text(
                        "UPDATE files SET status = 'queued', size_bytes = :size, modified_at = :mod,"
                        " error_step = NULL, error_message = NULL WHERE id = :id"
                    ),
                    {"id": file_id, "size": size, "mod": modified},
                )
            self._queue_job(conn, file_id, {"prev_status": prev_status})
        return outcome, file_id

    def _queue_job(self, conn, file_id: str, payload: dict) -> None:
        conn.execute(
            text(
                "UPDATE jobs SET status = 'cancelled', finished_at = :now"
                " WHERE kind = 'ingest_file' AND target_id = :f AND status IN ('queued','running')"
            ),
            {"f": file_id, "now": now_ms()},
        )
        conn.execute(
            text(
                "INSERT INTO jobs (id, kind, target_id, status, priority, payload)"
                " VALUES (:id, 'ingest_file', :f, 'queued', :p, :payload)"
            ),
            {"id": uuid7(), "f": file_id, "p": USER_PRIORITY, "payload": json.dumps(payload)},
        )

    def retry(self, file_id: str) -> None:
        with self.db.begin() as conn:
            row = conn.execute(
                text("SELECT status FROM files WHERE id = :id"), {"id": file_id}
            ).first()
            if row is None:
                raise KeyError(file_id)
            if self._runnable_count(conn) == 0 and self._waiting_count(conn) == 0:
                self._batch_floor = uuid7_floor()
            conn.execute(
                text(
                    "UPDATE files SET status = 'queued', error_step = NULL, error_message = NULL"
                    " WHERE id = :id"
                ),
                {"id": file_id},
            )
            self._queue_job(conn, file_id, {"prev_status": row.status})
        self._wake.set()

    # Removing files ---------------------------------------------------------

    def remove_file(self, file_id: str) -> None:
        """Take a file out of Burrow's index. The original file stays on disk."""
        with self.db.begin() as conn:
            self._cancel_jobs(conn, [file_id])
            result = conn.execute(text("DELETE FROM files WHERE id = :id"), {"id": file_id})
        if result.rowcount == 0:
            raise KeyError(file_id)
        self.vectors.delete_files([file_id])
        self._drop_cache([file_id])
        self._dirty_tables.update(self.vectors.tables())
        self._finish_batch_if_idle()

    def delete_collection_preview(self, collection_id: str) -> dict:
        """What deleting a collection removes, for the confirm dialog (M1-20)."""
        with self.db.connect() as conn:
            if not conn.execute(
                text("SELECT 1 FROM collections WHERE id = :c"), {"c": collection_id}
            ).first():
                raise KeyError(collection_id)
            only_here, shared = self._collection_files(conn, collection_id)
            chats = self._linked_chats(conn, collection_id, only_here)
        return {"files": len(only_here), "files_kept": len(shared), "chats": len(chats)}

    def delete_collection(self, collection_id: str) -> None:
        """M1-20: the collection, its files' passages and vectors, and its chats.

        A file that is also in another collection stays, minus this collection.
        The chats removed are those that searched this collection, those that
        searched any of the removed files, and those whose answers cite them,
        since their answers quote the removed text.
        """
        with self.db.begin() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM collections WHERE id = :c"), {"c": collection_id}
            ).first()
            if not exists:
                raise KeyError(collection_id)
            only_here, shared = self._collection_files(conn, collection_id)
            self._cancel_jobs(conn, only_here)
            for chat_id in self._linked_chats(conn, collection_id, only_here):
                # Messages, citations and their full-text rows go with the chat.
                conn.execute(text("DELETE FROM chats WHERE id = :id"), {"id": chat_id})
            for file_id in only_here:
                conn.execute(text("DELETE FROM files WHERE id = :id"), {"id": file_id})
            conn.execute(text("DELETE FROM collections WHERE id = :c"), {"c": collection_id})
        self.vectors.delete_files(only_here)
        for file_id in shared:
            self._sync_collections(file_id)
        self._drop_cache(only_here)
        self._dirty_tables.update(self.vectors.tables())
        self._finish_batch_if_idle()

    def _collection_files(self, conn, collection_id: str) -> tuple[list[str], list[str]]:
        """The collection's files: those only in it, and those also in another."""
        rows = conn.execute(
            text(
                "SELECT file_id, EXISTS (SELECT 1 FROM collection_files o"
                " WHERE o.file_id = cf.file_id AND o.collection_id != :c) AS shared"
                " FROM collection_files cf WHERE cf.collection_id = :c"
            ),
            {"c": collection_id},
        )
        only_here, shared = [], []
        for r in rows:
            (shared if r.shared else only_here).append(r.file_id)
        return only_here, shared

    def _linked_chats(self, conn, collection_id: str, file_ids: list[str]) -> list[str]:
        found = {
            r.id
            for r in conn.execute(
                text(
                    "SELECT id FROM chats WHERE json_extract(scope, '$.type') = 'collection'"
                    " AND json_extract(scope, '$.id') = :c"
                ),
                {"c": collection_id},
            )
        }
        if file_ids:
            ids = json.dumps(file_ids)
            found.update(
                r.id
                for r in conn.execute(
                    text(
                        "SELECT id FROM chats WHERE json_extract(scope, '$.type') = 'files'"
                        " AND EXISTS (SELECT 1 FROM json_each(chats.scope, '$.ids') s"
                        " WHERE s.value IN (SELECT value FROM json_each(:ids)))"
                    ),
                    {"ids": ids},
                )
            )
            found.update(
                r.chat_id
                for r in conn.execute(
                    text(
                        "SELECT DISTINCT m.chat_id FROM message_citations mc"
                        " JOIN messages m ON m.id = mc.message_id"
                        " WHERE mc.file_id IN (SELECT value FROM json_each(:ids))"
                    ),
                    {"ids": ids},
                )
            )
        return sorted(found)

    def _cancel_jobs(self, conn, file_ids: list[str]) -> None:
        for file_id in file_ids:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'cancelled', finished_at = :now WHERE"
                    " kind = 'ingest_file' AND target_id = :f AND status IN ('queued','running')"
                ),
                {"f": file_id, "now": now_ms()},
            )

    def _drop_cache(self, file_ids: list[str]) -> None:
        for file_id in file_ids:
            for suffix in (".json", ".chunks.json"):
                self._cache(file_id, suffix).unlink(missing_ok=True)

    def _sync_collections(self, file_id: str) -> None:
        with self.db.connect() as conn:
            ids = [
                r.collection_id
                for r in conn.execute(
                    text(
                        "SELECT collection_id FROM collection_files WHERE file_id = :f"
                        " ORDER BY collection_id"
                    ),
                    {"f": file_id},
                )
            ]
        self.vectors.set_collections(file_id, ids)

    # Running the queue ------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="burrow-import", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def set_embedder(self, embedder: Embedder | None) -> None:
        """Called when the embedding server starts or stops; waiting files then continue."""
        self.embedder = embedder
        self._wake.set()

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:  # never let the worker thread die
                log.exception("Import worker error")
                worked = False
            if not worked:
                self._wake.wait(timeout=2.0)
                self._wake.clear()

    def drain(self, limit: int = 1000) -> int:
        """Run jobs until none can run now. For tests and the command line."""
        done = 0
        while done < limit and self.run_once():
            done += 1
        return done

    def run_once(self) -> bool:
        if self.paused:
            return False
        job = self._claim()
        if job is None:
            self._finish_batch_if_idle()
            return False
        self._process(job)
        return True

    def _claim(self):
        now = now_ms()
        wait_clause = "" if self.embedder is not None else " AND (step IS NULL OR step != 'chunk')"
        with self.db.begin() as conn:
            job = conn.execute(
                text(
                    "SELECT id, target_id, step, attempts, payload FROM jobs"
                    " WHERE kind = 'ingest_file' AND status = 'queued'"
                    " AND (run_after IS NULL OR run_after <= :now)"
                    + wait_clause
                    + " ORDER BY priority DESC, id LIMIT 1"
                ),
                {"now": now},
            ).first()
            if job is None:
                return None
            conn.execute(
                text("UPDATE jobs SET status = 'running', started_at = :now WHERE id = :id"),
                {"id": job.id, "now": now},
            )
        return job

    def _process(self, job) -> None:
        file_id = job.target_id
        payload = json.loads(job.payload or "{}")
        start = STEPS.index(job.step) + 1 if job.step in STEPS else 0
        step = STEPS[start] if start < len(STEPS) else "embed"
        if start == 0:
            log.info("Importing %s", self._label(file_id))
        try:
            for step in STEPS[start:]:
                if step == "embed" and self.embedder is None:
                    raise _WaitForEmbedder
                self._set_file(file_id, status=STEP_STATUS[step])
                finished = getattr(self, f"_step_{step}")(file_id, payload)
                if finished:  # the file needs nothing more (it hasn't changed)
                    self._finish_job(job.id, "done", step)
                    log.info("%s hasn't changed since it was imported", self._label(file_id))
                    return
                self._mark_step(job.id, step)
            self._finish_job(job.id, "done", "embed")
            log.info("Imported %s", self._label(file_id))
        except _WaitForEmbedder:
            # Read and split, but the search model isn't running yet: the job keeps
            # its place after the chunk step and runs once an embedder is set.
            self._set_file(file_id, status="embedding")
            self._requeue(job.id, delay_ms=0, count_attempt=False)
        except EmbeddingUnavailable as exc:
            log.warning("Embedding server not answering: %s", exc)
            self._requeue(job.id, delay_ms=WAIT_FOR_EMBEDDER_MS, count_attempt=False)
        except parsers.ImportFailure as exc:
            self._fail(job.id, file_id, step, str(exc))
        except _Gone:
            self._finish_job(job.id, "cancelled", step)
        except Exception as exc:
            log.exception("Import of %s failed at %s", file_id, step)
            if job.attempts + 1 >= MAX_ATTEMPTS:
                self._fail(job.id, file_id, step, _plain_reason(step, exc))
            else:
                self._set_file(file_id, status="queued")
                self._requeue(job.id, delay_ms=2_000 * (job.attempts + 1), count_attempt=True)

    # The four steps. Each returns True when the file is finished early.

    def _step_fingerprint(self, file_id: str, payload: dict) -> bool:
        row = self._file(file_id)
        path = Path(row.path)
        if not path.is_file():
            raise parsers.ImportFailure("The file isn't at this location any more")
        digest = file_hash(path)
        stat = path.stat()
        unchanged = (
            digest == row.content_hash
            and payload.get("prev_status") == "ready"
            and self._has_passages(file_id)
        )
        self._set_file(
            file_id,
            content_hash=digest,
            size_bytes=stat.st_size,
            modified_at=stat.st_mtime_ns // 1_000_000,
        )
        if unchanged:
            self._set_file(file_id, status="ready")
            return True
        return False

    def _step_parse(self, file_id: str, payload: dict) -> bool:
        row = self._file(file_id)
        ocr = self._setting("ocr", True)
        parsed = parsers.parse(
            Path(row.path),
            ocr=ocr,
            docling_models=self.settings.data_dir / "models" / "docling",
            on_status=lambda status: self._set_file(file_id, status=status),
        )
        if not any(b.text.strip() or b.rows for b in parsed.blocks):
            if parsed.ocr_skipped_pages:
                raise parsers.ImportFailure("This file is scanned, and OCR is off in Settings")
            raise parsers.ImportFailure("Burrow found no text in this file")
        parsed.save(self._cache(file_id, ".json"))
        self._set_file(
            file_id,
            page_count=parsed.page_count,
            needs_ocr=int(parsed.needs_ocr),
            title=parsed.title,
            author=parsed.author,
        )
        return False

    def _step_chunk(self, file_id: str, payload: dict) -> bool:
        parsed = ParsedDocument.load(self._cache(file_id, ".json"))
        size, overlap = self._chunk_settings(file_id)
        chunks = chunk_document(parsed, size=size, overlap=overlap)
        path = self._cache(file_id, ".chunks.json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(c) for c in chunks]), encoding="utf-8")
        tmp.replace(path)
        return False

    def _step_embed(self, file_id: str, payload: dict) -> bool:
        raw = json.loads(self._cache(file_id, ".chunks.json").read_text(encoding="utf-8"))
        chunks = [Chunk(**{**c, "boxes": [Box(**b) for b in c["boxes"]]}) for c in raw]
        vectors = self.embedder.embed([c.embed_text for c in chunks]) if chunks else []
        dimension = self.embedder.dimension or (len(vectors[0]) if vectors else 0)
        name = table_name(self.embedder.model_id, dimension)
        row = self._file(file_id)
        with self.db.connect() as conn:
            collection_ids = [
                r.collection_id
                for r in conn.execute(
                    text(
                        "SELECT collection_id FROM collection_files WHERE file_id = :f"
                        " ORDER BY collection_id"
                    ),
                    {"f": file_id},
                )
            ]
        now = now_ms()
        ids = [uuid7() for _ in chunks]
        file_type = Path(row.path).suffix.lower().lstrip(".")
        lance_rows = [
            {
                "id": pid,
                "file_id": file_id,
                "collection_ids": collection_ids,
                "vector": vec,
                "text": c.text,
                "heading_path": c.heading_path,
                "kind": c.kind,
                "page_start": c.page_start,
                "doc_date": None,
                "file_type": file_type,
                "acl_key": None,
            }
            for pid, c, vec in zip(ids, chunks, vectors, strict=True)
        ]
        if self._file_or_none(file_id) is None:
            raise _Gone
        self.vectors.replace_file(name, dimension, file_id, lance_rows)
        with self.db.begin() as conn:
            self._ensure_model_row(conn, self.embedder.model_id, now)
            conn.execute(text("DELETE FROM passages WHERE file_id = :f"), {"f": file_id})
            for pid, c in zip(ids, chunks, strict=True):
                conn.execute(
                    text(
                        "INSERT INTO passages (id, file_id, ordinal, kind, text, token_count,"
                        " heading_path, page_start, page_end, boxes, is_ocr, created_at)"
                        " VALUES (:id, :f, :o, :k, :t, :n, :h, :ps, :pe, :b, :ocr, :now)"
                    ),
                    {
                        "id": pid,
                        "f": file_id,
                        "o": c.ordinal,
                        "k": c.kind,
                        "t": c.text,
                        "n": c.token_count,
                        "h": c.heading_path or None,
                        "ps": c.page_start,
                        "pe": c.page_end,
                        "b": json.dumps([asdict(b) for b in c.boxes]),
                        "ocr": int(c.is_ocr),
                        "now": now,
                    },
                )
            conn.execute(
                text(
                    "UPDATE collections SET embedding_model_id = :m, embedding_dim = :d,"
                    " updated_at = :now WHERE embedding_model_id IS NULL AND id IN"
                    " (SELECT collection_id FROM collection_files WHERE file_id = :f)"
                ),
                {"m": self.embedder.model_id, "d": dimension, "f": file_id, "now": now},
            )
            conn.execute(
                text("UPDATE files SET status = 'ready', indexed_at = :now WHERE id = :f"),
                {"f": file_id, "now": now},
            )
        self._dirty_tables.add(name)
        return False

    # Progress ---------------------------------------------------------------

    def status(self) -> dict:
        with self.db.connect() as conn:
            running = conn.execute(
                text(
                    "SELECT f.id, f.display_name, f.status FROM jobs j JOIN files f"
                    " ON f.id = j.target_id WHERE j.kind = 'ingest_file' AND j.status = 'running'"
                    " LIMIT 1"
                )
            ).first()
            waiting = self._waiting_count(conn)
            counts = {"total": 0, "done": 0, "failed": 0}
            if self._batch_floor is not None:
                for status, n in conn.execute(
                    text(
                        "SELECT status, COUNT(*) FROM jobs WHERE kind = 'ingest_file'"
                        " AND id >= :floor AND status != 'cancelled' GROUP BY status"
                    ),
                    {"floor": self._batch_floor},
                ):
                    counts["total"] += n
                    if status in ("done", "failed"):
                        counts[status] += n
            active = self._runnable_count(conn) > 0 or running is not None or waiting > 0
        return {
            "paused": self.paused,
            "active": active,
            **counts,
            "current": (
                {"file_id": running.id, "name": running.display_name, "status": running.status}
                if running
                else None
            ),
            "waiting_for": "embedding_model" if waiting else None,
            "waiting_files": waiting,
        }

    # Helpers ----------------------------------------------------------------

    def _recover(self) -> None:
        """After a crash or quit, jobs that were running go back in the queue."""
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'queued' WHERE kind = 'ingest_file'"
                    " AND status = 'running'"
                )
            )
            if self._runnable_count(conn) or self._waiting_count(conn):
                self._batch_floor = conn.execute(
                    text(
                        "SELECT MIN(id) FROM jobs WHERE kind = 'ingest_file' AND status = 'queued'"
                    )
                ).scalar()

    def _runnable_count(self, conn) -> int:
        wait_clause = "" if self.embedder is not None else " AND (step IS NULL OR step != 'chunk')"
        return conn.execute(
            text(
                "SELECT COUNT(*) FROM jobs WHERE kind = 'ingest_file'"
                " AND status IN ('queued','running')" + wait_clause
            )
        ).scalar()

    def _waiting_count(self, conn) -> int:
        if self.embedder is not None:
            return 0
        return conn.execute(
            text(
                "SELECT COUNT(*) FROM jobs WHERE kind = 'ingest_file' AND status = 'queued'"
                " AND step = 'chunk'"
            )
        ).scalar()

    def _finish_batch_if_idle(self) -> None:
        with self.db.connect() as conn:
            if self._runnable_count(conn) > 0:
                return
        for name in list(self._dirty_tables):
            self.vectors.rebuild_text_index(name)
            self._dirty_tables.discard(name)

    def _requeue(self, job_id: str, delay_ms: int, count_attempt: bool) -> None:
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'queued', run_after = :after,"
                    " attempts = attempts + :inc WHERE id = :id AND status = 'running'"
                ),
                {
                    "id": job_id,
                    "after": now_ms() + delay_ms if delay_ms else None,
                    "inc": int(count_attempt),
                },
            )

    def _mark_step(self, job_id: str, step: str) -> None:
        with self.db.begin() as conn:
            conn.execute(
                text("UPDATE jobs SET step = :s WHERE id = :id"), {"s": step, "id": job_id}
            )

    def _finish_job(self, job_id: str, status: str, step: str) -> None:
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = :st, step = :step, finished_at = :now"
                    " WHERE id = :id AND status = 'running'"
                ),
                {"st": status, "step": step, "id": job_id, "now": now_ms()},
            )

    def _label(self, file_id: str) -> str:
        with self.db.connect() as conn:
            row = conn.execute(
                text("SELECT path, display_name FROM files WHERE id = :id"), {"id": file_id}
            ).first()
        if row is None:
            return f"file {file_id}"
        return row.display_name or re.split(r"[\\/]", row.path)[-1]

    def _fail(self, job_id: str, file_id: str, step: str, reason: str) -> None:
        log.warning("Couldn't import %s (%s step): %s", self._label(file_id), step, reason)
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'failed', error = :e, finished_at = :now"
                    " WHERE id = :id"
                ),
                {"e": reason, "id": job_id, "now": now_ms()},
            )
            conn.execute(
                text(
                    "UPDATE files SET status = 'failed', error_step = :s, error_message = :e"
                    " WHERE id = :f"
                ),
                {"s": step, "e": reason, "f": file_id},
            )

    def _file(self, file_id: str):
        row = self._file_or_none(file_id)
        if row is None:
            raise _Gone
        return row

    def _file_or_none(self, file_id: str):
        with self.db.connect() as conn:
            return conn.execute(
                text("SELECT id, path, content_hash, status FROM files WHERE id = :id"),
                {"id": file_id},
            ).first()

    def _set_file(self, file_id: str, **values) -> None:
        if not values:
            return
        sets = ", ".join(f"{key} = :{key}" for key in values)
        with self.db.begin() as conn:
            conn.execute(
                text(f"UPDATE files SET {sets} WHERE id = :_id"), {**values, "_id": file_id}
            )

    def _has_passages(self, file_id: str) -> bool:
        with self.db.connect() as conn:
            n = conn.execute(
                text("SELECT COUNT(*) FROM passages WHERE file_id = :f"), {"f": file_id}
            ).scalar()
        return bool(n)

    def _setting(self, key: str, default):
        with self.db.connect() as conn:
            value = conn.execute(
                text("SELECT value FROM settings WHERE key = :k"), {"k": key}
            ).scalar()
        return default if value is None else json.loads(value)

    def _chunk_settings(self, file_id: str) -> tuple[int, int]:
        with self.db.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT c.chunk_size, c.chunk_overlap FROM collections c JOIN collection_files"
                    " cf ON cf.collection_id = c.id WHERE cf.file_id = :f ORDER BY cf.added_at"
                    " LIMIT 1"
                ),
                {"f": file_id},
            ).first()
        return (row.chunk_size, row.chunk_overlap) if row else (512, 64)

    def _ensure_model_row(self, conn, model_id: str, now: int) -> None:
        conn.execute(
            text(
                "INSERT OR IGNORE INTO models (id, name, role, source, status, added_at)"
                " VALUES (:id, :id, 'embedding', 'server', 'ready', :now)"
            ),
            {"id": model_id, "now": now},
        )

    def _cache(self, file_id: str, suffix: str) -> Path:
        return self.settings.data_dir / "files" / "parsed" / f"{file_id}{suffix}"


class _WaitForEmbedder(EmbeddingUnavailable):
    """The job keeps its place at the chunk step until the search model runs."""


class _Gone(Exception):
    """The file was removed while its import was running."""


def _walk(folder: Path):
    """Every file under a folder, skipping hidden ones and not following links."""
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if not name.startswith(".") and not name.startswith("~$"):
                yield Path(root) / name


def _plain_reason(step: str, exc: Exception) -> str:
    where = {
        "fingerprint": "reading",
        "parse": "reading",
        "chunk": "splitting",
        "embed": "indexing",
    }[step]
    return f"Something went wrong while {where} this file ({type(exc).__name__})"
