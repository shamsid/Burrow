"""Model downloads (M1-12): resumable, checked against the catalogue's hashes.

Each download is a ``download_model`` job. Files are written to
``models/<id>/<format>/<name>.part`` and continue from where they stopped with
an HTTP Range request. When a file is complete it is hashed (SHA-256, or the
git blob id for small files) and only then renamed into place, so a file
without ``.part`` has always passed its check.

A model's row reads ``downloading`` from the first byte until it is ready.
A download with no queued or running job is paused. Network failures keep the
job queued and retry with a growing wait, so the download continues by itself
once the connection is back. Offline mode pauses it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx
from sqlalchemy import Engine, text

from burrow_engine import catalogue
from burrow_engine.config import Settings
from burrow_engine.hardware import fit_label
from burrow_engine.ids import now_ms, uuid7
from burrow_engine.network import (
    HostNotAllowed,
    NetworkGate,
    NoticeNeeded,
    OfflineModeOn,
    is_loopback,
)

log = logging.getLogger("burrow.downloads")

KIND = "download_model"
CHUNK = 1024 * 1024
PROGRESS_EVERY_S = 0.5
DISK_MARGIN_BYTES = 512 * 1024 * 1024
MAX_WAIT_S = 60
CHECKSUM_TRIES = 2
TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=60.0, pool=15.0)

# Built-in search models go first: indexing needs them, chat doesn't.
PRIORITY_BUILT_IN = 10
PRIORITY_CHAT = 0

NO_CONNECTION = "No internet connection. It continues from here when you're back online."
SERVER_DOWN = "The download server didn't answer. Burrow keeps trying."
OFFLINE_MODE = "Offline mode is on. Turn it off to continue the download."
NOTICE_NEEDED = "Downloads from Hugging Face are no longer allowed. Allow them to continue."


class Paused(Exception):
    """The download was paused, by the person or by offline mode."""

    def __init__(self, reason: str | None = None):
        super().__init__(reason or "paused")
        self.reason = reason


class Failed(Exception):
    """A download that can't succeed by waiting; the reason is shown as is."""


def model_dir(settings: Settings, model_id: str) -> Path:
    return settings.data_dir / "models" / model_id


def verify(path: Path, spec: dict) -> bool:
    """True when the file matches the catalogue's SHA-256 or git blob id."""
    if path.stat().st_size != spec["size"]:
        return False
    if spec.get("sha256"):
        h = hashlib.sha256()
        expected = spec["sha256"]
    elif spec.get("git_sha1"):
        h = hashlib.sha1(usedforsecurity=False)
        h.update(b"blob %d\0" % spec["size"])
        expected = spec["git_sha1"]
    else:
        return False  # every catalogue file carries one of the two
    with path.open("rb") as fh:
        while block := fh.read(CHUNK):
            h.update(block)
    return h.hexdigest() == expected


class DownloadManager:
    def __init__(
        self,
        settings: Settings,
        db: Engine,
        gate: NetworkGate,
        mlx_available: Callable[[], bool] = lambda: False,
        memory_mb: Callable[[], int] = lambda: 0,
    ):
        self.settings = settings
        self.db = db
        self.gate = gate
        self.mlx_available = mlx_available
        self.memory_mb = memory_mb
        self.on_ready: list[Callable[[str], None]] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._current: str | None = None  # model id being downloaded
        self._pause_current = threading.Event()
        self._idle = threading.Event()
        self._idle.set()

    # Asking for downloads ---------------------------------------------------

    def start(self, model_id: str, with_search_models: bool = True) -> list[str]:
        """Queue a model (and, for a chat model, the search models it needs).

        Returns the ids queued. Raises KeyError for an unknown model and
        OfflineModeOn while offline mode is on, and NoticeNeeded until the person
        has accepted the notice for downloads from Hugging Face (M1-19).
        """
        model = catalogue.get(model_id)
        if model is None:
            raise KeyError(model_id)
        if self.gate.offline():
            raise OfflineModeOn("Offline mode is on")
        if not is_loopback(catalogue.HF_BASE) and not self.gate.consented("model_download"):
            raise NoticeNeeded("model_download")
        wanted = [model]
        if with_search_models and model["role"] == "chat":
            wanted = [m for m in catalogue.load() if m.get("built_in")] + wanted
        queued = []
        with self._lock, self.db.begin() as conn:
            for m in wanted:
                if self._is_ready(conn, m["id"]) or self._active_job(conn, m["id"]):
                    continue
                fmt = catalogue.format_for(m, self.mlx_available())
                self._upsert_row(conn, m, fmt)
                conn.execute(
                    text(
                        "INSERT INTO jobs (id, kind, target_id, status, priority, payload)"
                        " VALUES (:id, :kind, :t, 'queued', :p, :payload)"
                    ),
                    {
                        "id": uuid7(),
                        "kind": KIND,
                        "t": m["id"],
                        "p": PRIORITY_BUILT_IN if m.get("built_in") else PRIORITY_CHAT,
                        "payload": json.dumps({"format": fmt}),
                    },
                )
                queued.append(m["id"])
        self._wake.set()
        return queued

    def pause(self, model_id: str) -> None:
        with self._lock, self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'cancelled', finished_at = :now"
                    " WHERE kind = :kind AND target_id = :t AND status = 'queued'"
                ),
                {"kind": KIND, "t": model_id, "now": now_ms()},
            )
            if self._current == model_id:
                self._pause_current.set()

    def remove(self, model_id: str) -> None:
        """Stop any download and delete the model's files; the row goes back to available."""
        self.pause(model_id)
        deadline = time.monotonic() + 10
        while self._current == model_id and time.monotonic() < deadline:
            time.sleep(0.05)
        shutil.rmtree(model_dir(self.settings, model_id), ignore_errors=True)
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE models SET status = 'available', path = NULL, sha256 = NULL,"
                    " downloaded_bytes = 0 WHERE id = :id"
                ),
                {"id": model_id},
            )

    def retry_now(self) -> None:
        """Retry waiting downloads straight away (the Retry button)."""
        with self.db.begin() as conn:
            conn.execute(
                text("UPDATE jobs SET run_after = NULL WHERE kind = :kind AND status = 'queued'"),
                {"kind": KIND},
            )
        self._wake.set()

    # What the Models screen shows -------------------------------------------

    def describe(self) -> dict[str, dict]:
        """Download state per model id that has a row."""
        out: dict[str, dict] = {}
        now = now_ms()
        with self.db.connect() as conn:
            rows = conn.execute(
                text("SELECT id, status, path, size_bytes, downloaded_bytes, source FROM models")
            ).all()
            jobs = {
                j.target_id: j
                for j in conn.execute(
                    text(
                        "SELECT target_id, status, step, error, run_after FROM jobs"
                        " WHERE kind = :kind ORDER BY id"
                    ),
                    {"kind": KIND},
                )
            }
        for row in rows:
            job = jobs.get(row.id)
            state = {
                "downloaded_bytes": row.downloaded_bytes or 0,
                "total_bytes": row.size_bytes,
                "error": None,
            }
            if row.status == "ready":
                state["status"] = "ready"
            elif row.status == "failed":
                state["status"] = "failed"
                state["error"] = job.error if job else None
            elif row.status == "downloading":
                if job is not None and job.status == "running":
                    state["status"] = "verifying" if job.step == "verify" else "downloading"
                elif job is not None and job.status == "queued":
                    waiting = job.error and job.run_after and job.run_after > now
                    state["status"] = "waiting" if waiting else "queued"
                    state["error"] = job.error if waiting else None
                else:
                    state["status"] = "paused"
                    state["error"] = job.error if job is not None else None
            else:
                state["status"] = "available"
            out[row.id] = state
        return out

    def is_ready(self, model_id: str) -> bool:
        with self.db.connect() as conn:
            return self._is_ready(conn, model_id)

    def ready_path(self, model_id: str) -> Path | None:
        with self.db.connect() as conn:
            row = conn.execute(
                text("SELECT path FROM models WHERE id = :id AND status = 'ready'"),
                {"id": model_id},
            ).first()
        return Path(row.path) if row and row.path else None

    # The worker -------------------------------------------------------------

    def run(self) -> None:
        if self._thread is None:
            self._recover()
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="burrow-downloads", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._pause_current.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """For tests: wait until no job can run now."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.db.connect() as conn:
                due = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM jobs WHERE kind = :kind AND (status = 'running'"
                        " OR (status = 'queued' AND (run_after IS NULL OR run_after <= :now)))"
                    ),
                    {"kind": KIND, "now": now_ms()},
                ).scalar()
            if not due and self._idle.is_set():
                return True
            time.sleep(0.05)
        return False

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:  # never let the worker thread die
                log.exception("Download worker error")
                worked = False
            if not worked:
                self._wake.wait(timeout=1.0)
                self._wake.clear()

    def run_once(self) -> bool:
        job = self._claim()
        if job is None:
            return False
        self._idle.clear()
        try:
            self._run(job)
        finally:
            self._current = None
            self._pause_current.clear()
            self._idle.set()
        return True

    def _claim(self):
        now = now_ms()
        with self._lock, self.db.begin() as conn:
            job = conn.execute(
                text(
                    "SELECT id, target_id, attempts, payload FROM jobs WHERE kind = :kind"
                    " AND status = 'queued' AND (run_after IS NULL OR run_after <= :now)"
                    " ORDER BY priority DESC, id LIMIT 1"
                ),
                {"kind": KIND, "now": now},
            ).first()
            if job is None:
                return None
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'running', step = 'download', started_at = :now"
                    " WHERE id = :id"
                ),
                {"id": job.id, "now": now},
            )
            self._current = job.target_id
            self._pause_current.clear()
        return job

    def _run(self, job) -> None:
        model = catalogue.get(job.target_id)
        payload = json.loads(job.payload or "{}")
        if model is None:
            self._finish(job.id, "failed", "This model is no longer in Burrow's list.")
            return
        fmt = payload.get("format") or catalogue.format_for(model, self.mlx_available())
        log.info("Downloading %s (%s)", model["id"], fmt)
        try:
            path = self._download(job, model, fmt)
        except Paused as p:
            log.info("Download of %s paused: %s", model["id"], p.reason)
            self._finish(job.id, "cancelled", p.reason)
        except Failed as f:
            self._fail(job, model["id"], str(f))
        except OfflineModeOn:
            log.info("Download of %s waits: offline mode is on", model["id"])
            self._finish(job.id, "cancelled", OFFLINE_MODE)
        except NoticeNeeded:
            log.info("Download of %s waits for the network notice", model["id"])
            self._finish(job.id, "cancelled", NOTICE_NEEDED)
        except HostNotAllowed as exc:
            self._fail(job, model["id"], f"Burrow blocked a download address ({exc}).")
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code >= 500 or code == 429:
                self._wait_and_retry(job, SERVER_DOWN)
            else:
                self._fail(job, model["id"], f"The download address didn't work (HTTP {code}).")
        except httpx.TransportError:
            self._wait_and_retry(job, NO_CONNECTION)
        except OSError as exc:
            if exc.errno == 28:  # ENOSPC
                self._fail(job, model["id"], "The disk filled up during the download.")
            else:
                reason = exc.strerror or str(exc)
                self._fail(job, model["id"], f"Burrow couldn't write the model file: {reason}.")
        else:
            self._mark_ready(model, fmt, path)
            self._finish(job.id, "done", None)
            log.info("Downloaded %s to %s", model["id"], path)
            for callback in self.on_ready:
                try:
                    callback(model["id"])
                except Exception:
                    log.exception("on_ready callback failed for %s", model["id"])

    def _download(self, job, model: dict, fmt: str) -> Path:
        files = catalogue.files_for(model, fmt)
        folder = model_dir(self.settings, model["id"]) / fmt
        folder.mkdir(parents=True, exist_ok=True)
        total = sum(f["size"] for f in files)

        def have(f: dict) -> int:
            dest = folder / f["name"]
            if dest.exists():
                return dest.stat().st_size
            part = folder / (f["name"] + ".part")
            return min(part.stat().st_size, f["size"]) if part.exists() else 0

        remaining = total - sum(have(f) for f in files)
        free = shutil.disk_usage(folder).free
        if remaining + DISK_MARGIN_BYTES > free:
            need_gb = (remaining + DISK_MARGIN_BYTES - free) / 1e9
            raise Failed(f"Not enough free disk space. Free up {need_gb:.1f} GB and try again.")

        done_before = 0
        for f in files:
            dest = folder / f["name"]
            if dest.exists() and dest.stat().st_size == f["size"]:
                done_before += f["size"]
                continue
            self._fetch(job, f, folder, done_before, total)
            done_before += f["size"]
            self._progress(model["id"], done_before)
        main = max(files, key=lambda f: f["size"])
        return folder if fmt == "mlx" else folder / main["name"]

    def _fetch(self, job, spec: dict, folder: Path, done_before: int, total: int) -> None:
        dest = folder / spec["name"]
        part = folder / (spec["name"] + ".part")
        for attempt in range(CHECKSUM_TRIES):
            offset = part.stat().st_size if part.exists() else 0
            if offset > spec["size"]:
                part.unlink()
                offset = 0
            if offset < spec["size"]:
                self._stream(spec, part, offset, done_before, job.target_id)
            self._set_step(job.id, "verify")
            if verify(part, spec):
                part.replace(dest)
                self._set_step(job.id, "download")
                return
            part.unlink(missing_ok=True)
            log.warning("Checksum mismatch for %s (try %d)", spec["name"], attempt + 1)
            self._set_step(job.id, "download")
        raise Failed(
            "The downloaded file didn't match its checksum, so Burrow deleted it. Try again later."
        )

    def _stream(self, spec: dict, part: Path, offset: int, done_before: int, model_id: str):
        url = spec["url"]
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        last = 0.0
        with (
            self.gate.client("model_download", url, TIMEOUT) as client,
            client.stream("GET", url, headers=headers) as response,
        ):
            if response.status_code == 416 and offset:
                return  # nothing left to fetch; the hash check decides
            response.raise_for_status()
            if offset and response.status_code != 206:
                offset = 0  # the server ignored Range: start this file again
            mode = "ab" if offset else "wb"
            written = offset
            with part.open(mode) as out:
                for block in response.iter_bytes(CHUNK):
                    if self._pause_current.is_set():
                        raise Paused()
                    out.write(block)
                    written += len(block)
                    if written > spec["size"]:
                        break  # longer than the catalogue says: the hash check fails it
                    now = time.monotonic()
                    if now - last >= PROGRESS_EVERY_S:
                        last = now
                        out.flush()
                        self._progress(model_id, done_before + written)
                        if self.gate.offline() and not is_loopback(url):
                            raise Paused(OFFLINE_MODE)
            self._progress(model_id, done_before + min(written, spec["size"]))

    # Rows and jobs ----------------------------------------------------------

    def _is_ready(self, conn, model_id: str) -> bool:
        return bool(
            conn.execute(
                text(
                    "SELECT 1 FROM models WHERE id = :id AND status = 'ready' AND path IS NOT NULL"
                ),
                {"id": model_id},
            ).first()
        )

    def _active_job(self, conn, model_id: str) -> bool:
        return bool(
            conn.execute(
                text(
                    "SELECT 1 FROM jobs WHERE kind = :kind AND target_id = :t"
                    " AND status IN ('queued','running')"
                ),
                {"kind": KIND, "t": model_id},
            ).first()
        )

    def _upsert_row(self, conn, model: dict, fmt: str) -> None:
        needed = catalogue.memory_needed_mb(model, fmt)
        conn.execute(
            text(
                "INSERT INTO models (id, name, role, source, size_bytes, context_length,"
                " memory_needed_mb, fit_label, status, added_at)"
                " VALUES (:id, :name, :role, 'catalogue', :size, :ctx, :mem, :fit,"
                " 'downloading', :now)"
                " ON CONFLICT(id) DO UPDATE SET source = 'catalogue', status = 'downloading',"
                " size_bytes = excluded.size_bytes, context_length = excluded.context_length,"
                " memory_needed_mb = excluded.memory_needed_mb, fit_label = excluded.fit_label"
            ),
            {
                "id": model["id"],
                "name": model["name"],
                "role": model["role"],
                "size": catalogue.download_size(model, fmt),
                "ctx": model.get("context_length"),
                "mem": needed,
                "fit": fit_label(needed, self.memory_mb()),
                "now": now_ms(),
            },
        )

    def _mark_ready(self, model: dict, fmt: str, path: Path) -> None:
        files = model["formats"][fmt]["files"]
        main = max(files, key=lambda f: f["size"])
        size = catalogue.download_size(model, fmt)
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE models SET status = 'ready', path = :path, sha256 = :sha,"
                    " size_bytes = :size, downloaded_bytes = :size WHERE id = :id"
                ),
                {"id": model["id"], "path": str(path), "sha": main.get("sha256"), "size": size},
            )

    def _progress(self, model_id: str, done: int) -> None:
        with self.db.begin() as conn:
            conn.execute(
                text("UPDATE models SET downloaded_bytes = :d WHERE id = :id"),
                {"id": model_id, "d": done},
            )

    def _set_step(self, job_id: str, step: str) -> None:
        with self.db.begin() as conn:
            conn.execute(
                text("UPDATE jobs SET step = :s WHERE id = :id"), {"id": job_id, "s": step}
            )

    def _finish(self, job_id: str, status: str, error: str | None) -> None:
        with self.db.begin() as conn:
            conn.execute(
                text("UPDATE jobs SET status = :s, error = :e, finished_at = :now WHERE id = :id"),
                {"id": job_id, "s": status, "e": error, "now": now_ms()},
            )

    def _fail(self, job, model_id: str, reason: str) -> None:
        log.warning("Download of %s failed: %s", model_id, reason)
        self._finish(job.id, "failed", reason)
        with self.db.begin() as conn:
            conn.execute(
                text("UPDATE models SET status = 'failed' WHERE id = :id"), {"id": model_id}
            )

    def _wait_and_retry(self, job, reason: str) -> None:
        attempts = job.attempts + 1
        wait_s = min(MAX_WAIT_S, 2 ** min(attempts, 6))
        log.info("Download %s retries in %d s: %s", job.target_id, wait_s, reason)
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'queued', step = 'download', attempts = :a,"
                    " error = :e, run_after = :after WHERE id = :id AND status = 'running'"
                ),
                {"id": job.id, "a": attempts, "e": reason, "after": now_ms() + wait_s * 1000},
            )

    def _recover(self) -> None:
        """After a crash or quit, downloads that were running go back in the queue."""
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'queued', run_after = NULL"
                    " WHERE kind = :kind AND status = 'running'"
                ),
                {"kind": KIND},
            )
