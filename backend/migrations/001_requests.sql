CREATE TABLE IF NOT EXISTS requests (
 kind TEXT,
 external_id INTEGER,
 title TEXT,
 state TEXT,
 updated TEXT DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(kind, external_id)
);
