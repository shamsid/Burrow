-- Milestone 1 local metadata, from docs/database.md.
-- IDs are UUIDv7 text, times are Unix milliseconds, JSON columns are checked.

CREATE TABLE models (
  id               TEXT PRIMARY KEY,
  name             TEXT NOT NULL,
  role             TEXT NOT NULL CHECK (role IN ('chat','embedding','reranker','vision','speech')),
  source           TEXT NOT NULL DEFAULT 'catalogue',
  path             TEXT,
  sha256           TEXT,
  size_bytes       INTEGER,
  downloaded_bytes INTEGER NOT NULL DEFAULT 0,
  context_length   INTEGER,
  memory_needed_mb INTEGER,
  fit_label        TEXT CHECK (fit_label IN ('runs_well','runs_slowly','too_large')),
  status           TEXT NOT NULL DEFAULT 'available'
                   CHECK (status IN ('available','downloading','ready','failed')),
  added_at         INTEGER NOT NULL
);

CREATE TABLE collections (
  id                 TEXT PRIMARY KEY,
  name               TEXT NOT NULL UNIQUE,
  description        TEXT,
  embedding_model_id TEXT REFERENCES models(id),
  embedding_dim      INTEGER,
  chunk_size         INTEGER NOT NULL DEFAULT 512,
  chunk_overlap      INTEGER NOT NULL DEFAULT 64,
  created_at         INTEGER NOT NULL,
  updated_at         INTEGER NOT NULL
);

CREATE TABLE files (
  id            TEXT PRIMARY KEY,
  path          TEXT NOT NULL UNIQUE,
  display_name  TEXT,
  mime_type     TEXT,
  size_bytes    INTEGER,
  modified_at   INTEGER,
  content_hash  TEXT,
  status        TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','parsing','ocr','chunking','embedding','ready','failed')),
  error_step    TEXT,
  error_message TEXT,
  page_count    INTEGER,
  needs_ocr     INTEGER NOT NULL DEFAULT 0 CHECK (needs_ocr IN (0,1)),
  title         TEXT,
  author        TEXT,
  doc_date      TEXT,
  source_kind   TEXT NOT NULL DEFAULT 'local',
  created_at    INTEGER NOT NULL,
  indexed_at    INTEGER
);
CREATE INDEX files_status ON files(status);
CREATE INDEX files_hash ON files(content_hash);

CREATE TABLE collection_files (
  collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  file_id       TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  added_at      INTEGER NOT NULL,
  PRIMARY KEY (collection_id, file_id)
);
CREATE INDEX collection_files_file ON collection_files(file_id);

CREATE TABLE passages (
  id           TEXT PRIMARY KEY,
  file_id      TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  ordinal      INTEGER NOT NULL,
  kind         TEXT NOT NULL DEFAULT 'text' CHECK (kind IN ('text','table','figure','transcript')),
  text         TEXT NOT NULL,
  token_count  INTEGER,
  heading_path TEXT,
  page_start   INTEGER,
  page_end     INTEGER,
  boxes        TEXT CHECK (boxes IS NULL OR json_valid(boxes)),
  is_ocr       INTEGER NOT NULL DEFAULT 0 CHECK (is_ocr IN (0,1)),
  created_at   INTEGER NOT NULL
);
CREATE INDEX passages_file ON passages(file_id, ordinal);

CREATE TABLE jobs (
  id          TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,
  target_id   TEXT,
  step        TEXT,
  status      TEXT NOT NULL DEFAULT 'queued'
              CHECK (status IN ('queued','running','done','failed','cancelled')),
  attempts    INTEGER NOT NULL DEFAULT 0,
  priority    INTEGER NOT NULL DEFAULT 0,
  payload     TEXT CHECK (payload IS NULL OR json_valid(payload)),
  error       TEXT,
  run_after   INTEGER,
  started_at  INTEGER,
  finished_at INTEGER
);
CREATE INDEX jobs_next ON jobs(status, priority DESC, run_after);

CREATE TABLE chats (
  id             TEXT PRIMARY KEY,
  title          TEXT,
  scope          TEXT NOT NULL DEFAULT '{"type":"all"}' CHECK (json_valid(scope)),
  whole_document INTEGER NOT NULL DEFAULT 0 CHECK (whole_document IN (0,1)),
  model_id       TEXT REFERENCES models(id),
  created_at     INTEGER NOT NULL,
  updated_at     INTEGER NOT NULL
);
CREATE INDEX chats_updated ON chats(updated_at DESC);

CREATE TABLE messages (
  id               TEXT PRIMARY KEY,
  chat_id          TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  parent_id        TEXT REFERENCES messages(id),
  role             TEXT NOT NULL CHECK (role IN ('user','assistant','system','tool')),
  content          TEXT NOT NULL DEFAULT '',
  model_id         TEXT,
  not_found        INTEGER NOT NULL DEFAULT 0 CHECK (not_found IN (0,1)),
  passages_dropped INTEGER NOT NULL DEFAULT 0,
  tokens_in        INTEGER,
  tokens_out       INTEGER,
  latency_ms       INTEGER,
  created_at       INTEGER NOT NULL
);
CREATE INDEX messages_chat ON messages(chat_id, created_at);

CREATE TABLE message_citations (
  message_id   TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  number       INTEGER NOT NULL,
  passage_id   TEXT NOT NULL REFERENCES passages(id) ON DELETE CASCADE,
  file_id      TEXT NOT NULL,
  page         INTEGER,
  rerank_score REAL,
  PRIMARY KEY (message_id, number)
);

CREATE VIRTUAL TABLE messages_fts USING fts5(content, chat_title, message_id UNINDEXED);

CREATE TRIGGER messages_fts_insert AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(content, chat_title, message_id)
  VALUES (new.content, (SELECT title FROM chats WHERE id = new.chat_id), new.id);
END;
CREATE TRIGGER messages_fts_update AFTER UPDATE OF content ON messages BEGIN
  DELETE FROM messages_fts WHERE message_id = old.id;
  INSERT INTO messages_fts(content, chat_title, message_id)
  VALUES (new.content, (SELECT title FROM chats WHERE id = new.chat_id), new.id);
END;
CREATE TRIGGER messages_fts_delete AFTER DELETE ON messages BEGIN
  DELETE FROM messages_fts WHERE message_id = old.id;
END;
CREATE TRIGGER chats_title_fts AFTER UPDATE OF title ON chats BEGIN
  UPDATE messages_fts SET chat_title = new.title
  WHERE message_id IN (SELECT id FROM messages WHERE chat_id = new.id);
END;

CREATE TABLE settings (
  key        TEXT PRIMARY KEY,
  value      TEXT NOT NULL CHECK (json_valid(value)),
  updated_at INTEGER NOT NULL
);

CREATE TABLE consents (
  id         TEXT PRIMARY KEY,
  purpose    TEXT NOT NULL CHECK (purpose IN ('update_check','cloud_model','web_search','connector')),
  provider   TEXT,
  granted_at INTEGER NOT NULL,
  revoked_at INTEGER
);

CREATE TABLE network_log (
  id        TEXT PRIMARY KEY,
  purpose   TEXT NOT NULL,
  host      TEXT NOT NULL,
  bytes_out INTEGER NOT NULL DEFAULT 0,
  allowed   INTEGER NOT NULL CHECK (allowed IN (0,1)),
  at        INTEGER NOT NULL
);
CREATE INDEX network_log_at ON network_log(at);
