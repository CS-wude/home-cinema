CREATE TABLE jobs (
 id TEXT PRIMARY KEY, operation_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
 payload TEXT NOT NULL, payload_version INTEGER NOT NULL,
 state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
 worker_id TEXT, lease_token TEXT, lease_until REAL, next_run_at REAL NOT NULL,
 needs_reconcile INTEGER NOT NULL DEFAULT 0, error_code TEXT,
 created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE INDEX jobs_ready ON jobs(state,next_run_at,lease_until);
CREATE TABLE outbox (
 id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES jobs(id),
 kind TEXT NOT NULL, payload TEXT NOT NULL, created_at REAL NOT NULL,
 UNIQUE(task_id,kind)
);
