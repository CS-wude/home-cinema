ALTER TABLE sessions ADD COLUMN refresh_hash TEXT;
ALTER TABLE sessions ADD COLUMN refresh_expires_at REAL;
ALTER TABLE sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'device' CHECK(mode IN ('web','device'));
CREATE UNIQUE INDEX sessions_refresh_hash_idx ON sessions(refresh_hash) WHERE refresh_hash IS NOT NULL;
CREATE TABLE identity_audit (id INTEGER PRIMARY KEY, actor_id TEXT NOT NULL, target_id TEXT NOT NULL, action TEXT NOT NULL, created_at REAL NOT NULL);
