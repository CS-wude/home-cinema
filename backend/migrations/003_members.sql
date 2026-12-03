CREATE TABLE members (
 id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','member','child')),
 jellyfin_user_id TEXT, policy_revision INTEGER NOT NULL DEFAULT 1,
 max_rating INTEGER NOT NULL DEFAULT 12, timezone TEXT NOT NULL DEFAULT 'UTC',
 active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE sessions (
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES members(id),
 token_hash TEXT NOT NULL UNIQUE, device_id TEXT NOT NULL,
 expires_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0,
 policy_revision INTEGER NOT NULL
);
CREATE TABLE login_limits (
 username TEXT PRIMARY KEY, failures INTEGER NOT NULL, window_start REAL NOT NULL
);
