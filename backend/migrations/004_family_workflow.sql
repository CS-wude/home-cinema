CREATE TABLE media_catalog (
 media_key TEXT PRIMARY KEY, details TEXT NOT NULL, rating INTEGER, updated_at REAL NOT NULL
);
CREATE TABLE media_requests (
 id TEXT PRIMARY KEY, requester_id TEXT NOT NULL REFERENCES members(id),
 media_key TEXT NOT NULL REFERENCES media_catalog(media_key), scope TEXT NOT NULL,
 status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 created_at REAL NOT NULL, task_id TEXT, UNIQUE(requester_id,media_key,scope)
);
CREATE TABLE subscriptions (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES members(id),
 media_key TEXT NOT NULL REFERENCES media_catalog(media_key), scope TEXT NOT NULL,
 active INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1,
 UNIQUE(user_id,media_key)
);
CREATE TABLE family_events (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
 recipient_id TEXT NOT NULL REFERENCES members(id), kind TEXT NOT NULL,
 aggregate_id TEXT NOT NULL, payload TEXT NOT NULL, created_at REAL NOT NULL
);
