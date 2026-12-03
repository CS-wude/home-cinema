"""Encrypted source settings and user-bound, expiring candidate references."""

import asyncio
import hashlib
import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from cryptography.fernet import Fernet
from .rules import active_policy, validate_candidate_policy
from .subscriptions import FamilyStore
from .sources import make_source, aggregate


class SourceStore(FamilyStore):
    def __init__(self, path):
        super().__init__(path)
        key_path = self.path.parent / "sources.key"
        if not key_path.exists():
            descriptor, temp = tempfile.mkstemp(
                prefix=".sources-key-", dir=self.path.parent
            )
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(Fernet.generate_key())
                    output.flush()
                    os.fsync(output.fileno())
                try:
                    os.link(temp, key_path)
                except FileExistsError:
                    pass
            finally:
                os.unlink(temp)
        self.cipher = Fernet(key_path.read_bytes())

    def encrypt(self, value):
        return self.cipher.encrypt(json.dumps(value).encode()).decode()

    def decrypt(self, value):
        return json.loads(self.cipher.decrypt(value.encode()))

    def save(
        self,
        principal,
        *,
        name,
        type,
        config,
        id=None,
        revision=None,
        allowed_roles=None,
    ):
        if not name or len(name) > 100:
            raise ValueError("Invalid source name")
        if "type" in config:
            raise ValueError("Unexpected type in source configuration")
        make_source("validate", {**config, "type": type})
        if type == "local":
            if not config.get("root") or not Path(config["root"]).is_absolute():
                raise ValueError("Local root must be absolute")
        elif type != "manual" or "url" in config:
            u = urlsplit(config.get("url", ""))
            if (
                u.scheme not in ("http", "https")
                or not u.hostname
                or u.username
                or u.password
                or u.fragment
            ):
                raise ValueError("Configured source URL invalid")
        roles = ["admin", "member"] if allowed_roles is None else allowed_roles
        if not set(roles).issubset({"admin", "member"}):
            raise ValueError("Raw resource search is unavailable to children")
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if actor.role != "admin":
                raise PermissionError("Administrator required")
            if id:
                row = con.execute("SELECT * FROM sources WHERE id=?", (id,)).fetchone()
                if not row or row["revision"] != revision:
                    raise ValueError("Source revision conflict")
                con.execute(
                    "UPDATE sources SET name=?,type=?,config_cipher=?,allowed_roles=?,revision=revision+1 WHERE id=?",
                    (name, type, self.encrypt(config), json.dumps(roles), id),
                )
            else:
                id = uuid.uuid4().hex
                con.execute(
                    "INSERT INTO sources(id,name,type,config_cipher,allowed_roles) VALUES(?,?,?,?,?)",
                    (id, name, type, self.encrypt(config), json.dumps(roles)),
                )
            return {
                "id": id,
                "name": name,
                "type": type,
                "revision": (revision + 1) if revision else 1,
            }

    def list_for(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            return [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "type": r["type"],
                    "revision": r["revision"],
                    "enabled": bool(r["enabled"]),
                    "allowed_roles": json.loads(r["allowed_roles"]),
                }
                for r in con.execute("SELECT * FROM sources")
                if actor.role == "admin" or actor.role in json.loads(r["allowed_roles"])
            ]

    def cache_candidate(
        self, principal, source_id, public, private, *, now=None, source_revision=None
    ):
        now = time.time() if now is None else now
        with self.transaction() as con:
            actor = self.actor(con, principal)
            source = con.execute(
                "SELECT * FROM sources WHERE id=? AND enabled=1", (source_id,)
            ).fetchone()
            if not source or actor.role not in json.loads(source["allowed_roles"]):
                raise PermissionError("Source not available")
            if source_revision is not None and source["revision"] != source_revision:
                raise ValueError("Source changed during query")
            con.execute(
                "INSERT INTO source_candidates VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,candidate_id) DO UPDATE SET source_revision=excluded.source_revision,public_data=excluded.public_data,private_cipher=excluded.private_cipher,expires_at=excluded.expires_at",
                (
                    actor.user_id,
                    public["candidate_id"],
                    source_id,
                    source["revision"],
                    json.dumps(public),
                    self.encrypt(private),
                    now + 900,
                ),
            )

    def resolve_candidate(self, principal, candidate_id, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            actor = self.actor(con, principal)
            row = con.execute(
                "SELECT * FROM source_candidates WHERE user_id=? AND candidate_id=?",
                (actor.user_id, candidate_id),
            ).fetchone()
            if not row:
                raise PermissionError("Candidate not accessible")
            source = con.execute(
                "SELECT * FROM sources WHERE id=?", (row["source_id"],)
            ).fetchone()
            if (
                row["expires_at"] <= now
                or not source
                or not source["enabled"]
                or source["revision"] != row["source_revision"]
            ):
                raise ValueError("Candidate expired or source configuration changed")
            if actor.role not in json.loads(source["allowed_roles"]):
                raise PermissionError("Source not accessible")
            public = json.loads(row["public_data"])
            validate_candidate_policy(con, public)
            return {
                **self.decrypt(row["private_cipher"]),
                "source_config": self.decrypt(source["config_cipher"]),
                "public": json.loads(row["public_data"]),
            }

    async def search(self, principal, query, source_ids=()):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if actor.role == "child":
                raise PermissionError("Raw resource search is unavailable to children")
            policy = active_policy(con, query.policy_id) if query.policy_id else None
            rows = [
                dict(x)
                for x in con.execute("SELECT * FROM sources WHERE enabled=1")
                if actor.role in json.loads(x["allowed_roles"])
                and (not source_ids or x["id"] in source_ids)
            ]
        adapters = [
            make_source(
                x["id"], {"type": x["type"], **self.decrypt(x["config_cipher"])}
            )
            for x in rows
        ]
        result = await aggregate(query, adapters, include_private=True, policy=policy)
        revisions = {row["id"]: row["revision"] for row in rows}
        valid = []
        for item in result["items"]:
            private = item.pop("_private", {})
            item["candidate_id"] = hashlib.sha256(
                (
                    item["candidate_id"] + ":" + str(revisions[item["source_id"]])
                ).encode()
            ).hexdigest()
            try:
                self.cache_candidate(
                    actor,
                    item["source_id"],
                    item,
                    private,
                    source_revision=revisions[item["source_id"]],
                )
            except (ValueError, PermissionError):
                result["partial"] = True
                result["source_errors"].append(
                    {
                        "source_id": item["source_id"],
                        "code": "source_changed",
                        "message": "来源已变化，请重新搜索",
                    }
                )
                continue
            valid.append(item)
        result["items"] = valid
        return result
