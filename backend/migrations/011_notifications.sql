CREATE TABLE notification_preferences(user_id TEXT PRIMARY KEY REFERENCES members(id),settings TEXT NOT NULL);
CREATE TABLE notification_deliveries(id TEXT PRIMARY KEY,event_id TEXT NOT NULL,recipient_id TEXT NOT NULL REFERENCES members(id),channel TEXT NOT NULL,state TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,next_retry_at REAL,UNIQUE(event_id,recipient_id,channel));
CREATE TABLE notification_reads(user_id TEXT PRIMARY KEY REFERENCES members(id),last_sequence INTEGER NOT NULL DEFAULT 0);
