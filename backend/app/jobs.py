"""Durable task store with fenced leases and transactional completion events."""

import json
import time
import uuid
from contextlib import contextmanager, closing
from pathlib import Path
from .db import connect, migrate_database


class JobStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        migrate_database(self.path)

    @contextmanager
    def transaction(self):
        with closing(connect(self.path)) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                con.commit()
            except BaseException:
                con.rollback()
                raise

    def enqueue(self, operation_key, kind, payload, *, payload_version=1, now=None):
        now = time.time() if now is None else now
        if not operation_key or not kind:
            raise ValueError("Operation key and kind required")
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        with self.transaction() as con:
            existing = con.execute(
                "SELECT * FROM jobs WHERE operation_key=?", (operation_key,)
            ).fetchone()
            if existing:
                if (
                    existing["kind"],
                    existing["payload"],
                    existing["payload_version"],
                ) != (kind, encoded, payload_version):
                    raise ValueError("Operation key already has different intent")
                return dict(existing)
            job_id = uuid.uuid4().hex
            con.execute(
                "INSERT INTO jobs(id,operation_key,kind,payload,payload_version,state,next_run_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    operation_key,
                    kind,
                    encoded,
                    payload_version,
                    "pending",
                    now,
                    now,
                    now,
                ),
            )
            return dict(
                con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            )

    def get(self, job_id):
        with closing(connect(self.path)) as con:
            row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def get_by_operation(self, key):
        with closing(connect(self.path)) as con:
            row = con.execute(
                "SELECT * FROM jobs WHERE operation_key=?", (key,)
            ).fetchone()
            return dict(row) if row else None

    def claim_next(self, worker_id, *, now=None, lease_seconds=30):
        now = time.time() if now is None else now
        if not worker_id or lease_seconds <= 0:
            raise ValueError("Invalid lease")
        with self.transaction() as con:
            while True:
                row = con.execute(
                    "SELECT * FROM jobs WHERE (state IN ('pending','retry_wait') AND next_run_at<=?) OR (state IN ('running','reconciling') AND lease_until<=?) ORDER BY next_run_at,id LIMIT 1",
                    (now, now),
                ).fetchone()
                if row is None:
                    return None
                if row["payload_version"] != 1:
                    con.execute(
                        "UPDATE jobs SET state='failed',error_code='unsupported_payload_version',updated_at=? WHERE id=?",
                        (now, row["id"]),
                    )
                    continue
                state = (
                    "reconciling"
                    if row["state"] in ("running", "reconciling")
                    or row["needs_reconcile"]
                    else "running"
                )
                con.execute(
                    "UPDATE jobs SET state=?,attempts=attempts+1,worker_id=?,lease_token=?,lease_until=?,updated_at=? WHERE id=?",
                    (
                        state,
                        worker_id,
                        uuid.uuid4().hex,
                        now + lease_seconds,
                        now,
                        row["id"],
                    ),
                )
                return dict(
                    con.execute(
                        "SELECT * FROM jobs WHERE id=?", (row["id"],)
                    ).fetchone()
                )

    def renew(self, job_id, worker_id, lease_token, *, now=None, lease_seconds=300):
        now = time.time() if now is None else now
        if lease_seconds <= 0:
            raise ValueError("Lease must be positive")
        with self.transaction() as con:
            return bool(
                con.execute(
                    "UPDATE jobs SET lease_until=?,updated_at=? WHERE id=? AND worker_id=? AND lease_token=? AND lease_until>? AND state IN ('running','reconciling')",
                    (now + lease_seconds, now, job_id, worker_id, lease_token, now),
                ).rowcount
            )

    def finish(self, job_id, worker_id, lease_token, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            changed = con.execute(
                "UPDATE jobs SET state='succeeded',lease_until=NULL,updated_at=? WHERE id=? AND worker_id=? AND lease_token=? AND lease_until>? AND state IN ('running','reconciling')",
                (now, job_id, worker_id, lease_token, now),
            ).rowcount
            if changed:
                con.execute(
                    "INSERT INTO outbox VALUES(?,?,?,?,?)",
                    (uuid.uuid4().hex, job_id, "task.succeeded", "{}", now),
                )
            return bool(changed)

    def fail(
        self, job_id, worker_id, lease_token, *, retryable, uncertain=False, now=None
    ):
        now = time.time() if now is None else now
        with self.transaction() as con:
            row = con.execute(
                "SELECT * FROM jobs WHERE id=? AND worker_id=? AND lease_token=? AND lease_until>? AND state IN ('running','reconciling')",
                (job_id, worker_id, lease_token, now),
            ).fetchone()
            if not row:
                return False
            state = "retry_wait" if retryable and row["attempts"] < 5 else "failed"
            # Ambiguous writes must never enter execute again without reconciliation.
            con.execute(
                "UPDATE jobs SET state=?,needs_reconcile=?,next_run_at=?,lease_until=NULL,error_code=?,updated_at=? WHERE id=?",
                (
                    state,
                    int(uncertain or row["state"] == "reconciling"),
                    now + min(300, 2 ** row["attempts"] * 2),
                    "remote_outcome_unknown" if uncertain else "operation_failed",
                    now,
                    job_id,
                ),
            )
            return True

    def cancel(self, job_id):
        with self.transaction() as con:
            return bool(
                con.execute(
                    "UPDATE jobs SET state='cancelled',lease_until=NULL,updated_at=? WHERE id=? AND state NOT IN ('succeeded','failed','cancelled')",
                    (time.time(), job_id),
                ).rowcount
            )

    def events(self):
        with closing(connect(self.path)) as con:
            return [
                dict(x)
                for x in con.execute("SELECT * FROM outbox ORDER BY created_at,id")
            ]
