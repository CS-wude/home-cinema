"""Explicit admin quarantine: deterministic moves, conflict checks, reversible recovery."""

import os
import time
import uuid
import shutil
from pathlib import Path
from .source_store import SourceStore
from .file_moves import move_exclusive


def safe_path(value, roots):
    path = Path(value).absolute()
    if path.resolve() != path:
        raise ValueError("Symbolic links are not cleanup candidates")
    allowed = [Path(r).resolve() for r in roots]
    if (
        not any(path.is_relative_to(r) and path != r for r in allowed)
        or ".cinema-trash" in path.parts
    ):
        raise ValueError("Path outside configured roots")
    return path


def fingerprint(path):
    st = path.stat()
    if not path.is_file() or path.is_symlink():
        raise ValueError("Only regular files can be quarantined")
    return [st.st_size, st.st_mtime_ns, st.st_ino]


class StorageStore(SourceStore):
    def admin(self, con, principal):
        actor = self.actor(con, principal)
        if actor.role != "admin":
            raise PermissionError("Administrator required")
        return actor

    def preview_cleanup(self, principal, root, files, *, allowed_roots, media_keys=()):
        root = Path(root).absolute()
        if root.resolve() != root or root not in [
            Path(r).resolve() for r in allowed_roots
        ]:
            raise ValueError("Unknown media root")
        if not 0 < len(files) <= 100:
            raise ValueError("Select 1 to 100 files")
        if not media_keys:
            raise ValueError("Verified media identity required")
        id = uuid.uuid4().hex
        entries = []
        for i, value in enumerate(dict.fromkeys(files)):
            path = safe_path(value, allowed_roots)
            if not path.is_relative_to(root):
                raise ValueError("Mixed media roots")
            entries.append(
                {
                    "source": str(path),
                    "target": str(root / ".cinema-trash" / id / f"{i}-{path.name}"),
                    "fingerprint": fingerprint(path),
                    "media_keys": list(media_keys),
                    "identity_version": 2,
                }
            )
        with self.transaction() as con:
            actor = self.admin(con, principal)
            con.execute(
                "INSERT INTO cleanup_previews VALUES(?,?,1,'preview',?,?,?)",
                (
                    id,
                    actor.user_id,
                    time.time() + 900,
                    time.time() + 7 * 86400,
                    self.encrypt(entries),
                ),
            )
        return {
            "id": id,
            "revision": 1,
            "files": [
                {"name": Path(e["source"]).name, "bytes": e["fingerprint"][0]}
                for e in entries
            ],
            "bytes": sum(e["fingerprint"][0] for e in entries),
            "retention_days": 7,
        }

    def apply_cleanup(self, principal, id, revision, *, allowed_roots):
        with self.transaction() as con:
            self.admin(con, principal)
            row = con.execute(
                "SELECT * FROM cleanup_previews WHERE id=?", (id,)
            ).fetchone()
            if (
                not row
                or row["revision"] != revision
                or row["state"] != "preview"
                or row["expires_at"] <= time.time()
            ):
                raise ValueError("Preview expired or changed")
            entries = self.decrypt(row["manifest_cipher"])
            if not entries or any(
                e.get("identity_version") != 2 or not e.get("media_keys")
                for e in entries
            ):
                raise ValueError("Unverified legacy preview; create a fresh preview")
            for e in entries:
                if any(
                    con.execute(
                        "SELECT 1 FROM subscriptions WHERE active=1 AND media_key=?",
                        (key,),
                    ).fetchone()
                    for key in e.get("media_keys", [])
                ):
                    raise ValueError("Media has active household subscriptions")
                source = safe_path(e["source"], allowed_roots)
                target = Path(e["target"])
                if source.exists():
                    if fingerprint(source) != e["fingerprint"] or target.exists():
                        raise ValueError("File changed since preview")
                elif not target.exists() or fingerprint(target) != e["fingerprint"]:
                    raise ValueError("Cleanup recovery conflict")
            for e in entries:
                source = Path(e["source"])
                target = Path(e["target"])
                if not source.exists():
                    continue
                target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                if target.parent.resolve() != target.parent:
                    raise ValueError("Invalid quarantine directory")
                # Same-filesystem rename only: failure cannot leave a partially copied media file.
                move_exclusive(source, target, e["fingerprint"])
            con.execute(
                "UPDATE cleanup_previews SET state='quarantined',revision=revision+1 WHERE id=?",
                (id,),
            )
        return {
            "id": id,
            "revision": revision + 1,
            "quarantined": len(entries),
            "retained_until": row["retained_until"],
        }

    def restore(self, principal, id, *, allowed_roots):
        with self.transaction() as con:
            self.admin(con, principal)
            row = con.execute(
                "SELECT * FROM cleanup_previews WHERE id=?", (id,)
            ).fetchone()
            if not row or row["state"] not in ("preview", "quarantined"):
                raise ValueError("No retained files")
            entries = self.decrypt(row["manifest_cipher"])
            for e in entries:
                source = safe_path(e["source"], allowed_roots)
                target = Path(e["target"])
                if target.exists():
                    if (
                        source.exists()
                        or fingerprint(target) != e["fingerprint"]
                        or target.resolve() != target
                    ):
                        raise ValueError("Restore conflict")
                elif not source.exists() or fingerprint(source) != e["fingerprint"]:
                    raise ValueError("Restore recovery conflict")
            for e in entries:
                source = Path(e["source"])
                target = Path(e["target"])
                if target.exists():
                    source.parent.mkdir(parents=True, exist_ok=True)
                    move_exclusive(target, source, e["fingerprint"])
            con.execute(
                "UPDATE cleanup_previews SET state='restored',revision=revision+1 WHERE id=?",
                (id,),
            )
        return {"restored": len(entries)}

    def list_retained(self, principal):
        with self.transaction() as con:
            self.admin(con, principal)
            return [
                dict(r)
                for r in con.execute(
                    "SELECT id,revision,state,retained_until FROM cleanup_previews ORDER BY retained_until DESC LIMIT 100"
                )
            ]
