"""Recipient-scoped favorites, event cursors and tracking projections."""

import json
import time
from .notifications import NotificationStore
from .subscriptions import media_key
from .auth import authorize_media, stored_jellyfin_id


class PersonalStore(NotificationStore):
    def favorite(self, principal, key):
        key = media_key(key)
        with self.transaction() as con:
            actor = self.actor(con, principal)
            row = con.execute(
                "SELECT rating FROM media_catalog WHERE media_key=?", (key,)
            ).fetchone()
            if row is None:
                raise ValueError("Look up this title first")
            authorize_media(actor, rating=row["rating"])
            con.execute(
                "INSERT OR IGNORE INTO favorites VALUES(?,?,?)",
                (actor.user_id, key, time.time()),
            )
        return next(x for x in self.favorites(principal) if x["media_key"] == key)

    def favorites(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            result = []
            for row in con.execute(
                "SELECT favorites.*,details,rating FROM favorites JOIN media_catalog USING(media_key) WHERE user_id=? ORDER BY created_at DESC",
                (actor.user_id,),
            ):
                try:
                    authorize_media(actor, rating=row["rating"])
                except PermissionError:
                    continue
                result.append(
                    {
                        "media_key": row["media_key"],
                        "title": json.loads(row["details"]).get("title", ""),
                        "created_at": row["created_at"],
                    }
                )
            return result

    def unfavorite(self, principal, key):
        key = media_key(json.loads(key) if isinstance(key, str) else key)
        with self.transaction() as con:
            actor = self.actor(con, principal)
            con.execute(
                "DELETE FROM favorites WHERE user_id=? AND media_key=?",
                (actor.user_id, key),
            )
        return {"deleted": True}

    def notifications(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            cursor = con.execute(
                "SELECT last_sequence FROM notification_reads WHERE user_id=?",
                (actor.user_id,),
            ).fetchone()
            return [
                {
                    **dict(row),
                    "read": row["sequence"]
                    <= (cursor["last_sequence"] if cursor else 0),
                }
                for row in con.execute(
                    "SELECT * FROM family_events WHERE recipient_id=? ORDER BY sequence DESC LIMIT 100",
                    (actor.user_id,),
                )
                if self.event_visible(con, actor, row)
            ]

    def read_notifications(self, principal, sequence):
        if type(sequence) != int or sequence < 0:
            raise ValueError("Invalid event cursor")
        with self.transaction() as con:
            actor = self.actor(con, principal)
            latest = con.execute(
                "SELECT COALESCE(MAX(sequence),0) FROM family_events WHERE recipient_id=?",
                (actor.user_id,),
            ).fetchone()[0]
            con.execute(
                "INSERT INTO notification_reads VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET last_sequence=MAX(last_sequence,excluded.last_sequence)",
                (actor.user_id, min(latest, sequence)),
            )
        return {"read": True}

    def tracking(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            result = []
            rows = con.execute(
                "SELECT s.*,c.details,c.rating,t.payload,t.observed_at,a.payload AS availability,a.observed_at AS availability_observed FROM subscriptions s JOIN media_catalog c USING(media_key) LEFT JOIN tracking_snapshots t USING(media_key) LEFT JOIN media_availability a ON a.media_key=s.media_key AND a.user_id=s.user_id AND a.policy_revision=? AND a.jellyfin_user_id=? WHERE s.user_id=? AND s.active=1",
                (
                    actor.policy_revision,
                    stored_jellyfin_id(principal.jellyfin_user_id),
                    actor.user_id,
                ),
            )
            for row in rows:
                try:
                    authorize_media(actor, rating=row["rating"])
                except PermissionError:
                    continue
                snapshot = (
                    json.loads(row["payload"])
                    if row["payload"]
                    else {"state": "unknown", "label": "等待后台核对"}
                )
                if row["availability"]:
                    snapshot.update(json.loads(row["availability"]))
                    snapshot["availability_observed_at"] = row["availability_observed"]
                    snapshot["availability_stale"] = (
                        time.time() - row["availability_observed"] > 300
                    )
                result.append(
                    {
                        "id": row["id"],
                        "media_key": json.loads(row["media_key"]),
                        "title": json.loads(row["details"]).get("title", ""),
                        "scope": json.loads(row["scope"]),
                        **snapshot,
                        "observed_at": row["observed_at"],
                        "stale": row["observed_at"] is None
                        or time.time() - row["observed_at"] > 300,
                    }
                )
            return result
