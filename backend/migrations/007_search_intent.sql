ALTER TABLE subscriptions ADD COLUMN future_since REAL;
UPDATE subscriptions SET future_since=(SELECT MIN(created_at) FROM media_requests WHERE media_requests.requester_id=subscriptions.user_id AND media_requests.media_key=subscriptions.media_key AND media_requests.scope=subscriptions.scope AND status='approved') WHERE json_extract(scope,'$.mode')='future';
CREATE TABLE engine_search_commands(operation_key TEXT PRIMARY KEY, engine TEXT NOT NULL, payload TEXT NOT NULL, started_at REAL NOT NULL, remote_id INTEGER);
