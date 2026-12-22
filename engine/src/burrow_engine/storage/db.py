"""SQLite connection and the numbered-migration runner from docs/database.md.

Each file in ``migrations/`` is ``NNNN_name.sql``. A ``schema_migrations`` table
records version, name, applied time and checksum, and the engine refuses to
start if an applied file has changed. Before the first new migration on an
existing database, the file is copied to ``backups/`` (the last three are kept).
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from sqlalchemy import Engine, create_engine, event

from burrow_engine.ids import now_ms

BACKUPS_KEPT = 3


class MigrationError(RuntimeError):
    """The database does not match the migrations this engine ships."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def load_migrations() -> list[Migration]:
    folder = resources.files("burrow_engine.storage") / "migrations"
    found = []
    for item in folder.iterdir():
        if not item.name.endswith(".sql"):
            continue
        stem = item.name.removesuffix(".sql")
        number, _, name = stem.partition("_")
        found.append(Migration(int(number), name, item.read_text(encoding="utf-8")))
    found.sort(key=lambda m: m.version)
    versions = [m.version for m in found]
    if versions != list(range(1, len(found) + 1)):
        raise MigrationError(f"Migrations must be numbered 1..n without gaps, got {versions}")
    return found


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _backup(db_path: Path, backups: Path) -> None:
    backups.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_path, backups / f"app-{now_ms()}.db")
    old = sorted(backups.glob("app-*.db"))[:-BACKUPS_KEPT]
    for path in old:
        path.unlink()


def migrate(db_path: Path, backups: Path | None = None) -> list[int]:
    """Bring the database up to date. Returns the versions applied now."""
    migrations = load_migrations()
    existed = db_path.exists() and db_path.stat().st_size > 0
    conn = _connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
            " applied_at INTEGER NOT NULL, checksum TEXT NOT NULL)"
        )
        applied = {
            row[0]: row[1]
            for row in conn.execute("SELECT version, checksum FROM schema_migrations")
        }
        for m in migrations:
            if m.version in applied and applied[m.version] != m.checksum:
                raise MigrationError(
                    f"Migration {m.version:04d}_{m.name} changed after it was applied"
                )
        newest_known = migrations[-1].version if migrations else 0
        if applied and max(applied) > newest_known:
            raise MigrationError("The database is newer than this version of Burrow")

        pending = [m for m in migrations if m.version not in applied]
        if pending and existed and backups is not None:
            _backup(db_path, backups)
        for m in pending:
            conn.execute("BEGIN")
            try:
                for statement in _split(m.sql):
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
                    (m.version, m.name, now_ms(), m.checksum),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return [m.version for m in pending]
    finally:
        conn.close()


def _split(sql: str) -> list[str]:
    """Split a migration into statements, keeping trigger bodies whole."""
    statements, buffer = [], []
    for line in sql.splitlines():
        stripped = line.strip()
        if not buffer and (not stripped or stripped.startswith("--")):
            continue
        buffer.append(line)
        candidate = "\n".join(buffer)
        if stripped.endswith(";") and sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buffer = []
    if "".join(buffer).strip():
        raise MigrationError("Migration ends with an incomplete statement")
    return statements


def make_engine(db_path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):  # pragma: no cover - exercised via tests
        dbapi_conn.execute("PRAGMA foreign_keys = ON")

    return engine
