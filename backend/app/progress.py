"""Per-member playback progress ordered by server session, then client sequence."""

import time
from datetime import datetime, timezone
from .subscriptions import FamilyStore


def instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp requires timezone")
    return parsed.timestamp()


class ProgressStore(FamilyStore):
    def save_progress(self, principal, update):
        for key in ("sequence", "position_ticks", "duration_ticks"):
            if type(update[key]) != int or not 0 <= update[key] <= 2**63 - 1:
                raise ValueError("Invalid playback progress")
        if (
            update["position_ticks"] > update["duration_ticks"]
            and update["duration_ticks"] > 0
        ):
            raise ValueError("Position beyond duration")
        with self.transaction() as con:
            actor = self.actor(con, principal)
            session = con.execute(
                "SELECT * FROM playback_sessions WHERE id=? AND user_id=?",
                (update["session_id"], actor.user_id),
            ).fetchone()
            if (
                not session
                or session["item_id"] != update["item_id"]
                or session["device_id"] != update["device_id"]
                or session["policy_revision"] != actor.policy_revision
                or session["revoked_at"]
                or instant(session["expires_at"]) <= time.time()
            ):
                raise PermissionError("Playback session unavailable")
            existing = con.execute(
                "SELECT * FROM playback_progress WHERE user_id=? AND item_id=?",
                (actor.user_id, update["item_id"]),
            ).fetchone()
            if existing:
                older = (instant(session["created_at"]), session["id"]) < (
                    instant(existing["session_started"]),
                    existing["session_id"],
                )
                if older or (
                    existing["session_id"] == session["id"]
                    and existing["sequence"] >= update["sequence"]
                ):
                    return dict(existing)
            con.execute(
                "INSERT INTO playback_progress VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,item_id) DO UPDATE SET session_id=excluded.session_id,sequence=excluded.sequence,position_ticks=excluded.position_ticks,duration_ticks=excluded.duration_ticks,finished=excluded.finished,session_started=excluded.session_started,updated_at=excluded.updated_at",
                (
                    actor.user_id,
                    update["item_id"],
                    session["id"],
                    update["sequence"],
                    update["position_ticks"],
                    update["duration_ticks"],
                    int(bool(update["finished"])),
                    session["created_at"],
                    time.time(),
                ),
            )
            return dict(
                con.execute(
                    "SELECT * FROM playback_progress WHERE user_id=? AND item_id=?",
                    (actor.user_id, update["item_id"]),
                ).fetchone()
            )

    def list_progress(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            return [
                dict(x)
                for x in con.execute(
                    "SELECT * FROM playback_progress WHERE user_id=? ORDER BY updated_at DESC LIMIT 100",
                    (actor.user_id,),
                )
            ]
