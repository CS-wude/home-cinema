CREATE TABLE playback_sessions(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,item_id TEXT NOT NULL,device_id TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,policy_revision INTEGER NOT NULL,revoked_at TEXT,mode TEXT NOT NULL,upstream_path TEXT NOT NULL,jellyfin_user_id TEXT NOT NULL,play_session_id TEXT);
CREATE TABLE playback_assets(session_id TEXT NOT NULL REFERENCES playback_sessions(id) ON DELETE CASCADE,id TEXT NOT NULL,upstream_path TEXT NOT NULL,PRIMARY KEY(session_id,id));
CREATE INDEX playback_expiry ON playback_sessions(expires_at);
