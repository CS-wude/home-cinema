CREATE TABLE web_push_devices (
 user_id TEXT NOT NULL REFERENCES members(id), device_id TEXT NOT NULL,
 token_cipher TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY(user_id,device_id)
);
CREATE TRIGGER revoke_push_device_on_session_revocation AFTER UPDATE OF revoked ON sessions
WHEN OLD.revoked=0 AND NEW.revoked=1
BEGIN
 DELETE FROM web_push_devices WHERE user_id=NEW.user_id AND device_id=NEW.device_id;
 DELETE FROM push_devices WHERE user_id=NEW.user_id AND device_id=NEW.device_id;
END;
