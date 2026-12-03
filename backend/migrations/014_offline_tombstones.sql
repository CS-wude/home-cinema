CREATE TABLE offline_grants_new(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES members(id),item_id TEXT NOT NULL,device_id TEXT NOT NULL,policy_revision INTEGER NOT NULL,jellyfin_user_id TEXT NOT NULL,state TEXT NOT NULL,expires_at REAL NOT NULL,created_at REAL NOT NULL,upstream_cipher TEXT NOT NULL,byte_length INTEGER,content_hash TEXT,error_code TEXT);
INSERT INTO offline_grants_new SELECT * FROM offline_grants;
DROP TABLE offline_grants;
ALTER TABLE offline_grants_new RENAME TO offline_grants;
CREATE UNIQUE INDEX offline_active_device ON offline_grants(user_id,item_id,device_id,policy_revision) WHERE state IN ('preparing','ready');
