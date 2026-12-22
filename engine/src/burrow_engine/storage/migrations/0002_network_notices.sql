-- M1-19: a notice before anything leaves the computer.
-- Consents now cover model downloads too, the one outgoing purpose that
-- milestone 1 ships. SQLite can't change a CHECK, so the table is rebuilt.
CREATE TABLE consents_new (
  id         TEXT PRIMARY KEY,
  purpose    TEXT NOT NULL CHECK (purpose IN
               ('model_download','update_check','cloud_model','web_search','connector')),
  provider   TEXT,
  granted_at INTEGER NOT NULL,
  revoked_at INTEGER
);
INSERT INTO consents_new SELECT id, purpose, provider, granted_at, revoked_at FROM consents;
DROP TABLE consents;
ALTER TABLE consents_new RENAME TO consents;
CREATE INDEX consents_purpose ON consents(purpose, revoked_at);
