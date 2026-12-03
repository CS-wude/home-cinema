CREATE TABLE quality_policies(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, enabled INTEGER NOT NULL, definition TEXT NOT NULL);
CREATE TABLE quality_policy_history(policy_id TEXT NOT NULL, revision INTEGER NOT NULL, actor_id TEXT NOT NULL REFERENCES members(id), snapshot TEXT NOT NULL, PRIMARY KEY(policy_id,revision));
ALTER TABLE media_requests RENAME TO old_media_requests;
CREATE TABLE media_requests(id TEXT PRIMARY KEY, requester_id TEXT NOT NULL REFERENCES members(id), media_key TEXT NOT NULL REFERENCES media_catalog(media_key), scope TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, task_id TEXT, policy_id TEXT REFERENCES quality_policies(id), policy_snapshot TEXT);
INSERT INTO media_requests(id,requester_id,media_key,scope,status,revision,created_at,task_id) SELECT id,requester_id,media_key,scope,status,revision,created_at,task_id FROM old_media_requests;
DROP TABLE old_media_requests;
CREATE INDEX media_requests_requester_media ON media_requests(requester_id,media_key,scope);
ALTER TABLE subscriptions ADD COLUMN policy_id TEXT REFERENCES quality_policies(id);
ALTER TABLE subscriptions ADD COLUMN policy_snapshot TEXT;
