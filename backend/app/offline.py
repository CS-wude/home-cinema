"""Device-bound offline preparation with a private, verified server cache."""

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
import httpx
from .source_store import SourceStore
from .auth import AuthStore, stored_jellyfin_id
from .worker import TerminalJobError

MAX_FILE = 5 * 1024**3
MEMBER_QUOTA = 20 * 1024**3


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class InvalidResume(ValueError):
    pass


def download_file(client, url, destination, *, max_bytes=MAX_FILE, check=lambda: None):
    part = destination.with_suffix(".part")
    checkpoint = destination.with_suffix(".resume")
    for attempt in range(2):
        offset = part.stat().st_size if part.exists() else 0
        saved = {}
        if checkpoint.exists():
            try:
                saved = json.loads(checkpoint.read_text())
            except (ValueError, OSError):
                saved = {}
        if (
            not saved.get("validator")
            or saved.get("url_hash") != hashlib.sha256(url.encode()).hexdigest()
        ):
            offset = 0
        headers = (
            {"Range": f"bytes={offset}-", "If-Range": saved["validator"]}
            if offset
            else {}
        )
        try:
            with client.stream("GET", url, headers=headers) as response:
                mime = response.headers.get("content-type", "").split(";")[0].lower()
                if (
                    mime
                    and not mime.startswith(("video/", "audio/"))
                    and mime not in ("application/octet-stream", "application/mp4")
                ):
                    raise TerminalJobError("Offline source is not media")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise InvalidResume("Encoded offline stream")
                total = None
                etag = response.headers.get("etag", "")
                modified = response.headers.get("last-modified", "")
                validator = etag if etag and not etag.startswith("W/") else modified
                if response.status_code == 206:
                    match = re.fullmatch(
                        r"bytes (\d+)-(\d+)/(\d+)",
                        response.headers.get("content-range", ""),
                    )
                    if (
                        not match
                        or int(match[1]) != offset
                        or int(match[2]) < offset
                        or int(match[3]) <= int(match[2])
                    ):
                        raise InvalidResume("Invalid resume response")
                    total = int(match[3])
                    expected = int(match[2]) - offset + 1
                    if offset and (
                        validator != saved.get("validator")
                        or saved.get("total") not in (None, total)
                    ):
                        raise InvalidResume("Media changed during resume")
                elif response.status_code == 200:
                    offset = 0
                    expected = (
                        int(response.headers["content-length"])
                        if "content-length" in response.headers
                        else None
                    )
                    total = expected
                elif response.status_code == 416:
                    raise InvalidResume("Stale offline checkpoint")
                else:
                    raise ConnectionError("Offline source unavailable")
                if total is not None and total > max_bytes:
                    raise TerminalJobError("Offline file exceeds quota")
                checkpoint.write_text(
                    json.dumps(
                        {
                            "url_hash": hashlib.sha256(url.encode()).hexdigest(),
                            "validator": validator,
                            "total": total,
                        }
                    )
                )
                os.chmod(checkpoint, 0o600)
                count = 0
                with part.open("ab" if offset else "wb") as output:
                    os.chmod(part, 0o600)
                    for chunk in response.iter_bytes(1024 * 1024):
                        check()
                        count += len(chunk)
                        if offset + count > max_bytes:
                            raise TerminalJobError("Offline file exceeds quota")
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                if (
                    expected is not None
                    and count != expected
                    or total is not None
                    and offset + count != total
                ):
                    raise ConnectionError("Incomplete offline response")
            check()
            digest = digest_file(part)
            size = part.stat().st_size
            part.replace(destination)
            checkpoint.unlink(missing_ok=True)
            return size, digest
        except InvalidResume:
            part.unlink(missing_ok=True)
            checkpoint.unlink(missing_ok=True)
            if attempt:
                raise
    raise ValueError("Offline preparation failed")


class OfflineStore(SourceStore):
    @property
    def cache(self):
        path = self.path.parent / "offline-cache"
        path.mkdir(mode=0o700, exist_ok=True)
        return path

    def public(self, row):
        return {
            k: row[k]
            for k in (
                "id",
                "item_id",
                "device_id",
                "state",
                "expires_at",
                "created_at",
                "byte_length",
                "content_hash",
                "error_code",
            )
        } | {
            "download_path": (
                f"/api/v1/offline/grants/{row['id']}/download?device_id={row['device_id']}"
                if row["state"] == "ready"
                else None
            )
        }

    def grant(
        self,
        principal,
        item_id,
        device_id,
        url,
        *,
        ttl=259200,
        now=None,
        explicit_version=False,
    ):
        now = time.time() if now is None else now
        if not re.fullmatch("[a-zA-Z0-9_-]{1,200}", device_id):
            raise ValueError("Invalid device identifier")
        if not 3600 <= ttl <= 604800:
            raise ValueError("Invalid offline expiry")
        with self.transaction() as con:
            actor = self.actor(con, principal)
            member = con.execute(
                "SELECT * FROM members WHERE id=?", (actor.user_id,)
            ).fetchone()
            if not principal.jellyfin_user_id or stored_jellyfin_id(
                member["jellyfin_user_id"]
            ) != stored_jellyfin_id(principal.jellyfin_user_id):
                raise PermissionError("Media mapping required")
            old = con.execute(
                "SELECT * FROM offline_grants WHERE user_id=? AND item_id=? AND device_id=? AND policy_revision=? ORDER BY created_at DESC LIMIT 1",
                (actor.user_id, item_id, device_id, actor.policy_revision),
            ).fetchone()
            if (
                old
                and old["expires_at"] > now
                and old["state"] in ("preparing", "ready")
            ):
                if (
                    explicit_version
                    and self.decrypt(old["upstream_cipher"])["url"] != url
                ):
                    raise ValueError("Active offline grant uses another version")
                return self.public(old)
            quota = con.execute(
                "SELECT COUNT(*),COALESCE(SUM(CASE WHEN byte_length IS NULL THEN ? ELSE byte_length END),0) FROM offline_grants WHERE user_id=? AND state IN ('preparing','ready') AND expires_at>?",
                (MAX_FILE, actor.user_id, now),
            ).fetchone()
            if quota[0] >= 10 or quota[1] + MAX_FILE > MEMBER_QUOTA:
                raise ValueError("Offline quota exceeded")
            if old:
                con.execute(
                    "UPDATE offline_grants SET state=CASE WHEN expires_at<=? THEN 'expired' ELSE 'failed' END WHERE id=?",
                    (now, old["id"]),
                )
            id = uuid.uuid4().hex
            con.execute(
                "INSERT INTO offline_grants(id,user_id,item_id,device_id,policy_revision,jellyfin_user_id,state,expires_at,created_at,upstream_cipher) VALUES(?,?,?,?,?,?,'preparing',?,?,?)",
                (
                    id,
                    actor.user_id,
                    item_id,
                    device_id,
                    actor.policy_revision,
                    principal.jellyfin_user_id,
                    now + ttl,
                    now,
                    self.encrypt({"url": url}),
                ),
            )
            row = dict(
                con.execute("SELECT * FROM offline_grants WHERE id=?", (id,)).fetchone()
            )
            # Enqueue in the same transaction so no grant can be stranded by a crash.
            payload = json.dumps(
                {"grant_id": id}, sort_keys=True, separators=(",", ":")
            )
            con.execute(
                "INSERT INTO jobs(id,operation_key,kind,payload,payload_version,state,next_run_at,created_at,updated_at) VALUES(?,?, 'offline_prepare',?,1,'pending',?,?,?)",
                (uuid.uuid4().hex, "offline:" + id, payload, now, now, now),
            )
            return self.public(row)

    def authorize(self, principal, id, device_id, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            self.actor(con, principal)
            row = con.execute(
                "SELECT * FROM offline_grants WHERE id=? AND user_id=?",
                (id, principal.user_id),
            ).fetchone()
            member = con.execute(
                "SELECT jellyfin_user_id FROM members WHERE id=?", (principal.user_id,)
            ).fetchone()
            if (
                not row
                or row["state"] not in ("ready", "preparing")
                or row["expires_at"] <= now
                or row["device_id"] != device_id
                or row["policy_revision"] != principal.policy_revision
                or row["jellyfin_user_id"]
                != stored_jellyfin_id(principal.jellyfin_user_id)
                or row["jellyfin_user_id"]
                != stored_jellyfin_id(member["jellyfin_user_id"])
            ):
                raise PermissionError("Offline grant unavailable")
            return dict(row)

    def list_for(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            return [
                self.public(dict(row))
                for row in con.execute(
                    "SELECT * FROM offline_grants WHERE user_id=? AND policy_revision=? AND jellyfin_user_id=? AND expires_at>? AND state IN ('preparing','ready','failed') ORDER BY created_at DESC",
                    (
                        actor.user_id,
                        actor.policy_revision,
                        stored_jellyfin_id(principal.jellyfin_user_id),
                        time.time(),
                    ),
                )
            ]

    def revoke(self, principal, id):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if not con.execute(
                "UPDATE offline_grants SET state='revoked' WHERE id=? AND user_id=?",
                (id, actor.user_id),
            ).rowcount:
                raise PermissionError("Offline grant unavailable")
        for path in (
            self.cache / id,
            (self.cache / id).with_suffix(".part"),
            (self.cache / id).with_suffix(".resume"),
        ):
            path.unlink(missing_ok=True)

    def cleanup(self):
        with self.transaction() as con:
            con.execute(
                "UPDATE offline_grants SET state='expired' WHERE expires_at<=? AND state IN ('preparing','ready')",
                (time.time(),),
            )
            con.execute(
                "UPDATE offline_grants SET state='failed',error_code='preparation_failed' WHERE state='preparing' AND EXISTS(SELECT 1 FROM jobs WHERE operation_key='offline:'||offline_grants.id AND state IN ('failed','cancelled'))"
            )
            con.execute(
                "UPDATE offline_grants SET state='revoked' WHERE state IN ('preparing','ready') AND NOT EXISTS(SELECT 1 FROM members WHERE members.id=offline_grants.user_id AND active=1 AND members.policy_revision=offline_grants.policy_revision AND members.jellyfin_user_id=offline_grants.jellyfin_user_id)"
            )
            terminal = {
                r[0]
                for r in con.execute(
                    "SELECT id FROM offline_grants WHERE state NOT IN ('preparing','ready')"
                )
            }
            for id in terminal:
                for path in (
                    self.cache / id,
                    (self.cache / id).with_suffix(".part"),
                    (self.cache / id).with_suffix(".resume"),
                ):
                    path.unlink(missing_ok=True)


class OfflineHandler:
    def __init__(self, store, *, client_factory=None):
        self.store = store
        self.client_factory = client_factory or httpx.Client

    def on_terminal_failure(self, job):
        id = json.loads(job["payload"])["grant_id"]
        with self.store.transaction() as con:
            con.execute(
                "UPDATE offline_grants SET state='failed',error_code='preparation_failed' WHERE id=? AND state='preparing'",
                (id,),
            )
            for path in (
                self.store.cache / id,
                (self.store.cache / id).with_suffix(".part"),
                (self.store.cache / id).with_suffix(".resume"),
            ):
                path.unlink(missing_ok=True)

    def context(self, job):
        id = json.loads(job["payload"])["grant_id"]
        with self.store.transaction() as con:
            row = con.execute(
                "SELECT * FROM offline_grants WHERE id=?", (id,)
            ).fetchone()
            if not row:
                raise TerminalJobError("Offline grant removed")
            lease = con.execute(
                "SELECT state,lease_token,lease_until FROM jobs WHERE id=?",
                (job["id"],),
            ).fetchone()
            if (
                lease is None
                or lease["state"] not in ("running", "reconciling")
                or lease["lease_token"] != job.get("lease_token")
                or (lease["lease_until"] or 0) <= time.time()
            ):
                raise TerminalJobError("Offline task lost lease")
            row = dict(row)
            member = con.execute(
                "SELECT * FROM members WHERE id=?", (row["user_id"],)
            ).fetchone()
            if not member or not member["active"]:
                raise TerminalJobError("Member disabled")
            canonical = stored_jellyfin_id(member["jellyfin_user_id"])
            if not canonical or AuthStore._mapping_in_use(con, canonical, member["id"]):
                raise TerminalJobError("Media identity mapping unavailable")
            actor = AuthStore.principal(member, verified_mapping=canonical)
        try:
            self.store.authorize(actor, id, row["device_id"])
        except PermissionError as exc:
            raise TerminalJobError("Offline grant revoked") from exc
        return row, actor

    def reconcile(self, job):
        row, actor = self.context(job)
        path = self.store.cache / row["id"]
        if row["state"] == "ready":
            return path.exists() and digest_file(path) == row["content_hash"]
        return False

    def execute(self, job):
        from . import components, playback

        row, actor = self.context(job)
        asyncio.run(playback.entitled_item(actor, row["item_id"]))
        path = self.store.cache / row["id"]
        url = playback.upstream_url(
            row["item_id"], self.store.decrypt(row["upstream_cipher"])["url"]
        )

        def check():
            self.context(job)

        with self.client_factory(
            timeout=httpx.Timeout(30, connect=5),
            follow_redirects=False,
            trust_env=False,
            headers={
                "X-Emby-Token": components.setting("jellyfin", "api_key"),
                "Accept-Encoding": "identity",
            },
        ) as client:
            expected = row["byte_length"]
            if expected is None:
                with client.stream("HEAD", url) as head:
                    value = head.headers.get("content-length", "")
                    if head.status_code == 200 and value.isdecimal():
                        expected = int(value)
            if expected is not None and not 0 < expected <= MAX_FILE:
                raise TerminalJobError("Offline file exceeds quota")
            part = path.with_suffix(".part")
            existing = part.stat().st_size if part.exists() else 0
            required = max(
                0, (expected if expected is not None else MAX_FILE) - existing
            )
            if shutil.disk_usage(self.store.cache).free < required + 256 * 1024**2:
                raise TerminalJobError("Insufficient offline cache space")
            size, digest = download_file(client, url, path, check=check)
            if expected is not None and size != expected:
                raise TerminalJobError("Offline media length changed")
        self.context(job)
        with self.store.transaction() as con:
            con.execute(
                "UPDATE offline_grants SET state='ready',byte_length=?,content_hash=? WHERE id=? AND state='preparing'",
                (size, digest, row["id"]),
            )
            self.store.event(con, actor.user_id, "offline.ready", row["id"])
