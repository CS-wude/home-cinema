"""Member intent is separate from shared engine state. Approval and jobs commit atomically."""

import json
import time
import uuid
from contextlib import closing
from .auth import authorize_media, AuthStore
from .jobs import JobStore
from .db import connect


def media_key(value):
    if (
        set(value) != {"kind", "provider", "external_id"}
        or value["kind"] not in ("tv", "movie")
        or value["provider"] not in ("tvdb", "tmdb")
    ):
        raise ValueError("Invalid media identity")
    if not str(value["external_id"]).isdigit() or int(value["external_id"]) <= 0:
        raise ValueError("Invalid external ID")
    return json.dumps(
        {**value, "external_id": str(int(value["external_id"]))},
        sort_keys=True,
        separators=(",", ":"),
    )


def scope_json(value):
    mode = value.get("mode")
    if mode in ("all_regular", "future") and set(value) == {"mode"}:
        result = {"mode": mode}
    elif mode == "seasons" and set(value) == {"mode", "seasons"}:
        numbers = value["seasons"]
        if (
            not numbers
            or len(numbers) > 500
            or any(type(x) != int or x < 0 for x in numbers)
        ):
            raise ValueError("Invalid seasons")
        result = {"mode": mode, "seasons": sorted(set(numbers))}
    elif mode == "episodes" and set(value) == {"mode", "episodes"}:
        if not value["episodes"] or len(value["episodes"]) > 5000:
            raise ValueError("Invalid episodes")
        entries = []
        for episode in value["episodes"]:
            if (
                set(episode) != {"season", "episode", "order"}
                or type(episode["season"]) != int
                or type(episode["episode"]) != int
                or episode["season"] < 0
                or episode["episode"] <= 0
                or episode["order"] not in ("aired", "dvd", "absolute")
            ):
                raise ValueError("Invalid episode")
            entries.append(episode)
        result = {
            "mode": mode,
            "episodes": sorted(
                entries, key=lambda x: (x["season"], x["episode"], x["order"])
            ),
        }
    else:
        raise ValueError("Invalid subscription scope")
    return json.dumps(result, sort_keys=True, separators=(",", ":"))


class FamilyStore(JobStore):
    @staticmethod
    def actor(con, principal):
        row = con.execute(
            "SELECT * FROM members WHERE id=? AND active=1 AND policy_revision=?",
            (principal.user_id, principal.policy_revision),
        ).fetchone()
        if not row:
            raise PermissionError("Member session is no longer valid")
        return AuthStore.principal(row)

    def cache_media(self, key, details, *, rating=None):
        with self.transaction() as con:
            con.execute(
                "INSERT INTO media_catalog VALUES(?,?,?,?) ON CONFLICT(media_key) DO UPDATE SET details=excluded.details,rating=excluded.rating,updated_at=excluded.updated_at",
                (media_key(key), json.dumps(details), rating, time.time()),
            )

    def allowed_media(self, con, actor, key):
        row = con.execute(
            "SELECT * FROM media_catalog WHERE media_key=?", (key,)
        ).fetchone()
        if not row:
            raise PermissionError("Media identity not verified")
        authorize_media(actor, rating=row["rating"])
        return row

    def event(self, con, recipient, kind, aggregate):
        con.execute(
            "INSERT INTO family_events(id,recipient_id,kind,aggregate_id,payload,created_at) VALUES(?,?,?,?,?,?)",
            (uuid.uuid4().hex, recipient, kind, aggregate, "{}", time.time()),
        )

    def enqueue_sync(
        self, con, key, operation, search_scope=None, search_subscription_revision=None
    ):
        payload = json.dumps(
            {
                "media_key": json.loads(key),
                "search_scope": search_scope,
                "search_subscription_revision": search_subscription_revision,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        job_id = uuid.uuid4().hex
        now = time.time()
        con.execute(
            "INSERT OR IGNORE INTO jobs(id,operation_key,kind,payload,payload_version,state,next_run_at,created_at,updated_at) VALUES(?,?,?, ?,1,'pending',?,?,?)",
            (job_id, operation, "sync_subscription", payload, now, now, now),
        )
        return dict(
            con.execute(
                "SELECT * FROM jobs WHERE operation_key=?", (operation,)
            ).fetchone()
        )

    def activate(self, con, row):
        if row["policy_id"]:
            from .rules import active_policy

            snapshot = json.loads(row["policy_snapshot"])
            if active_policy(con, row["policy_id"]) != snapshot:
                raise ValueError("Policy revision changed")
            conflicts = con.execute(
                """SELECT 1 FROM subscriptions s JOIN members m ON m.id=s.user_id
                WHERE s.media_key=? AND s.user_id<>? AND s.active=1 AND m.active=1
                AND json_extract(s.policy_snapshot,'$.quality_profile_id')<>? LIMIT 1""",
                (row["media_key"], row["requester_id"], snapshot["quality_profile_id"]),
            ).fetchone()
            if conflicts:
                raise ValueError("Household quality profile conflict")
        con.execute(
            "INSERT INTO subscriptions(id,user_id,media_key,scope,future_since) VALUES(?,?,?,?,?) ON CONFLICT(user_id,media_key) DO UPDATE SET scope=excluded.scope,future_since=excluded.future_since,active=1,revision=subscriptions.revision+1",
            (
                uuid.uuid4().hex,
                row["requester_id"],
                row["media_key"],
                row["scope"],
                (
                    row["created_at"]
                    if json.loads(row["scope"])["mode"] == "future"
                    else None
                ),
            ),
        )
        con.execute(
            "UPDATE subscriptions SET policy_id=?,policy_snapshot=? WHERE user_id=? AND media_key=?",
            (
                row["policy_id"],
                row["policy_snapshot"],
                row["requester_id"],
                row["media_key"],
            ),
        )
        return self.enqueue_sync(
            con,
            row["media_key"],
            "request:" + row["id"] + ":approve",
            search_scope=json.loads(row["scope"]),
            search_subscription_revision=con.execute(
                "SELECT revision FROM subscriptions WHERE user_id=? AND media_key=?",
                (row["requester_id"], row["media_key"]),
            ).fetchone()[0],
        )

    def request_media(
        self, principal, key, scope, policy_id=None, verified_revision=None
    ):
        key = media_key(key)
        scope = scope_json(scope)
        if (
            json.loads(key)["kind"] == "movie"
            and json.loads(scope)["mode"] != "all_regular"
        ):
            raise ValueError("Movie scope must be all_regular")
        with self.transaction() as con:
            actor = self.actor(con, principal)
            self.allowed_media(con, actor, key)
            from .rules import active_policy

            snapshot = (
                json.dumps(
                    active_policy(con, policy_id, json.loads(key)["kind"]),
                    sort_keys=True,
                )
                if policy_id
                else None
            )
            if (
                verified_revision is not None
                and json.loads(snapshot)["revision"] != verified_revision
            ):
                raise ValueError("Verified policy changed")
            existing = con.execute(
                "SELECT * FROM media_requests WHERE requester_id=? AND media_key=? AND scope=? AND policy_snapshot IS ? AND (status='pending' OR (status='approved' AND EXISTS(SELECT 1 FROM subscriptions s WHERE s.user_id=requester_id AND s.media_key=media_requests.media_key AND s.scope=media_requests.scope AND s.active=1 AND s.policy_snapshot IS media_requests.policy_snapshot))) ORDER BY created_at DESC LIMIT 1",
                (actor.user_id, key, scope, snapshot),
            ).fetchone()
            if existing:
                return dict(existing)
            count = con.execute(
                "SELECT COUNT(*) FROM media_requests WHERE requester_id=? AND created_at>?",
                (actor.user_id, time.time() - 86400),
            ).fetchone()[0]
            if actor.role != "admin" and count >= 10:
                raise ValueError("Daily request quota exceeded")
            request_id = uuid.uuid4().hex
            status = "approved" if actor.role == "admin" else "pending"
            con.execute(
                "INSERT INTO media_requests(id,requester_id,media_key,scope,status,created_at,policy_id,policy_snapshot) VALUES(?,?,?,?,?,?,?,?)",
                (
                    request_id,
                    actor.user_id,
                    key,
                    scope,
                    status,
                    time.time(),
                    policy_id,
                    snapshot,
                ),
            )
            row = dict(
                con.execute(
                    "SELECT * FROM media_requests WHERE id=?", (request_id,)
                ).fetchone()
            )
            if status == "approved":
                task = self.activate(con, row)
                con.execute(
                    "UPDATE media_requests SET task_id=? WHERE id=?",
                    (task["id"], request_id),
                )
            self.event(con, actor.user_id, "request." + status, request_id)
            return dict(
                con.execute(
                    "SELECT * FROM media_requests WHERE id=?", (request_id,)
                ).fetchone()
            )

    def approve_request(self, principal, request_id, revision):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if actor.role != "admin":
                raise PermissionError("Administrator required")
            row = con.execute(
                "SELECT * FROM media_requests WHERE id=?", (request_id,)
            ).fetchone()
            if not row:
                raise ValueError("Request not found")
            if row["status"] == "approved" and row["task_id"]:
                return dict(
                    con.execute(
                        "SELECT * FROM jobs WHERE id=?", (row["task_id"],)
                    ).fetchone()
                )
            if row["revision"] != revision or row["status"] != "pending":
                raise ValueError("Request revision or state conflict")
            target = con.execute(
                "SELECT * FROM members WHERE id=? AND active=1", (row["requester_id"],)
            ).fetchone()
            if not target:
                raise ValueError("Requester is disabled")
            self.allowed_media(con, AuthStore.principal(target), row["media_key"])
            task = self.activate(con, row)
            con.execute(
                "UPDATE media_requests SET status='approved',revision=revision+1,task_id=? WHERE id=?",
                (task["id"], request_id),
            )
            self.event(con, row["requester_id"], "request.approved", request_id)
            return task

    def reject_request(self, principal, request_id, revision):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if actor.role != "admin":
                raise PermissionError("Administrator required")
            changed = con.execute(
                "UPDATE media_requests SET status='rejected',revision=revision+1 WHERE id=? AND revision=? AND status='pending'",
                (request_id, revision),
            ).rowcount
            if not changed:
                raise ValueError("Request revision or state conflict")
            row = con.execute(
                "SELECT * FROM media_requests WHERE id=?", (request_id,)
            ).fetchone()
            self.event(con, row["requester_id"], "request.rejected", request_id)

    def subscriptions(self, principal, *, include_inactive=False):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            return [
                dict(x)
                for x in con.execute(
                    "SELECT * FROM subscriptions WHERE user_id=?"
                    + ("" if include_inactive else " AND active=1"),
                    (actor.user_id,),
                )
            ]

    def unsubscribe(self, principal, subscription_id, revision):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            row = con.execute(
                "SELECT * FROM subscriptions WHERE id=? AND user_id=?",
                (subscription_id, actor.user_id),
            ).fetchone()
            if not row:
                raise PermissionError("Subscription not accessible")
            if row["revision"] != revision:
                raise ValueError("Subscription revision conflict")
            con.execute(
                "UPDATE subscriptions SET active=0,revision=revision+1 WHERE id=?",
                (subscription_id,),
            )
            self.enqueue_sync(
                con,
                row["media_key"],
                "subscription:" + subscription_id + ":cancel:" + str(revision),
            )
            self.event(con, actor.user_id, "subscription.cancelled", subscription_id)

    def desired_state(self, key):
        with closing(connect(self.path)) as con:
            rows = con.execute(
                """SELECT s.scope,s.future_since,s.policy_snapshot FROM subscriptions s
                JOIN members m ON m.id=s.user_id WHERE s.media_key=? AND s.active=1 AND m.active=1
                ORDER BY s.id""",
                (media_key(key),),
            ).fetchall()
        intents = []
        profiles = set()
        for row in rows:
            intent = json.loads(row["scope"])
            if intent["mode"] == "future":
                intent["future_since"] = row["future_since"]
            intents.append(intent)
            if row["policy_snapshot"]:
                profiles.add(json.loads(row["policy_snapshot"])["quality_profile_id"])
        return intents, profiles

    def desired_scopes(self, key):
        return self.desired_state(key)[0]

    def requests_for(self, principal, *, pending=False):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if pending and actor.role != "admin":
                raise PermissionError("Administrator required")
            rows = con.execute(
                (
                    "SELECT * FROM media_requests WHERE status='pending' ORDER BY created_at"
                    if pending
                    else "SELECT * FROM media_requests WHERE requester_id=? ORDER BY created_at DESC"
                ),
                () if pending else (actor.user_id,),
            )
            return [dict(x) for x in rows]

    def job_count(self):
        with closing(connect(self.path)) as con:
            return con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
