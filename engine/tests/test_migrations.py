import sqlite3

import pytest

from burrow_engine.storage import db
from burrow_engine.storage.db import MigrationError, migrate

M1_TABLES = {
    "collections",
    "files",
    "collection_files",
    "passages",
    "jobs",
    "chats",
    "messages",
    "message_citations",
    "messages_fts",
    "models",
    "settings",
    "consents",
    "network_log",
}


def tables(path):
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    return names


def test_creates_all_milestone_1_tables(tmp_path):
    path = tmp_path / "app.db"
    assert migrate(path) == [1, 2]
    assert M1_TABLES <= tables(path)


def test_consents_cover_model_downloads(tmp_path):
    path = tmp_path / "app.db"
    migrate(path)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO consents (id, purpose, provider, granted_at) VALUES ('a', 'model_download', 'x', 1)"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO consents (id, purpose, granted_at) VALUES ('b', 'telemetry', 1)")
    conn.close()


def test_second_run_applies_nothing(tmp_path):
    path = tmp_path / "app.db"
    migrate(path)
    assert migrate(path, backups=tmp_path / "backups") == []
    assert not (tmp_path / "backups").exists()


def test_changed_migration_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    migrate(path)
    original = db.load_migrations()
    changed = [db.Migration(m.version, m.name, m.sql + "\n-- edited") for m in original]
    monkeypatch.setattr(db, "load_migrations", lambda: changed)
    with pytest.raises(MigrationError):
        migrate(path)


def test_backup_before_new_migration(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    migrate(path)
    current = db.load_migrations()
    extra = db.Migration(len(current) + 1, "extra", "CREATE TABLE extra (id TEXT PRIMARY KEY);")
    monkeypatch.setattr(db, "load_migrations", lambda: current + [extra])
    assert migrate(path, backups=tmp_path / "backups") == [extra.version]
    assert len(list((tmp_path / "backups").glob("app-*.db"))) == 1


def test_fts_follows_messages(tmp_path):
    path = tmp_path / "app.db"
    migrate(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO chats (id, title, created_at, updated_at) VALUES ('c1','Leases',1,1)")
    conn.execute(
        "INSERT INTO messages (id, chat_id, role, content, created_at)"
        " VALUES ('m1','c1','user','When does the Oakfield lease renew?',1)"
    )
    hits = conn.execute("SELECT message_id FROM messages_fts WHERE messages_fts MATCH 'oakfield'")
    assert [r[0] for r in hits] == ["m1"]
    conn.execute("DELETE FROM messages WHERE id='m1'")
    assert conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0] == 0
    conn.close()
