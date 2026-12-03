"""Encrypted source transfer intents and bounded source staging."""

import hashlib
import json
import os
import re
import stat
import time
import uuid
from xml.parsers import expat
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from .engines.qbittorrent import QBittorrent
from .sources import configured_url
from .source_store import SourceStore
from .rules import validate_candidate_policy
from .worker import TerminalJobError


@contextmanager
def local_stream(root, source):
    relative = source.relative_to(root)
    if not relative.parts or ".." in relative.parts:
        raise TerminalJobError()
    directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in relative.parts[:-1]:
            child = os.open(component, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(
            relative.parts[-1],
            os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
            dir_fd=directory,
        )
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise TerminalJobError()
            yield stream
    finally:
        os.close(directory)


def torrent_hash(body):
    """Hash the exact encoded info dictionary without re-encoding it."""
    offset = 0
    info = None

    def parse(depth):
        nonlocal offset, info
        if depth > 48 or offset >= len(body):
            raise ValueError("Invalid torrent")
        start = offset
        tag = body[offset : offset + 1]
        if tag in (b"d", b"l"):
            offset += 1
            while body[offset : offset + 1] != b"e":
                key = parse(depth + 1)
                if tag == b"d":
                    if not isinstance(key, bytes):
                        raise ValueError("Invalid torrent key")
                    first = offset
                    parse(depth + 1)
                    if depth == 0 and key == b"info":
                        if info or body[first : first + 1] != b"d":
                            raise ValueError("Invalid torrent info")
                        info = hashlib.sha1(body[first:offset]).hexdigest()
            offset += 1
        elif tag == b"i":
            end = body.index(b"e", start + 1)
            if not re.fullmatch(rb"-?(0|[1-9][0-9]{0,19})", body[start + 1 : end]):
                raise ValueError("Invalid torrent integer")
            offset = end + 1
        else:
            end = body.index(b":", start, start + 12)
            digits = body[start:end]
            if not digits.isdigit():
                raise ValueError("Invalid torrent string")
            offset = end + 1 + int(digits)
            if offset > len(body):
                raise ValueError("Truncated torrent")
            return body[end + 1 : offset]

    parse(0)
    if offset != len(body) or not info:
        raise ValueError("Invalid torrent metadata")
    return info


def validate_nzb(body):
    parser = expat.ParserCreate(namespace_separator=" ")
    elements = []

    def element(name, attrs):
        if not elements or name.split()[-1] == "segment":
            if len(elements) < 2:
                elements.append(name.split()[-1])

    def forbidden(*args):
        raise ValueError("Unsafe NZB")

    parser.StartDoctypeDeclHandler = forbidden
    parser.StartElementHandler = element
    parser.Parse(body, True)
    if not elements or elements[0] != "nzb" or "segment" not in elements:
        raise ValueError("Invalid NZB")


class TransferStore(SourceStore):
    def public(self, row, con=None):
        result = {
            key: row[key] for key in ("id", "candidate_id", "state", "created_at")
        }
        intent = self.decrypt(row["intent_cipher"])
        result.update(
            {
                key: intent[key]
                for key in ("byte_length", "sha256", "progress")
                if key in intent
            }
        )
        if con is None:
            from contextlib import closing
            from .db import connect

            with closing(connect(self.path)) as reader:
                job = reader.execute(
                    "SELECT state FROM jobs WHERE id=?", (row["id"],)
                ).fetchone()
        else:
            job = con.execute(
                "SELECT state FROM jobs WHERE id=?", (row["id"],)
            ).fetchone()
        result["can_retry"] = bool(job and job["state"] in ("failed", "retry_wait"))
        return result

    def submit(self, principal, candidate):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if actor.role == "child":
                raise PermissionError()
            old = con.execute(
                "SELECT * FROM source_transfers WHERE user_id=? AND candidate_id=?",
                (actor.user_id, candidate),
            ).fetchone()
            if old:
                return self.public(old, con)
            row = con.execute(
                """SELECT c.*,s.config_cipher,s.allowed_roles FROM source_candidates c
                JOIN sources s ON s.id=c.source_id AND s.enabled=1 AND s.revision=c.source_revision
                WHERE c.user_id=? AND c.candidate_id=? AND c.expires_at>?""",
                (actor.user_id, candidate, time.time()),
            ).fetchone()
            if not row or actor.role not in json.loads(row["allowed_roles"]):
                raise PermissionError()
            intent = {
                **self.decrypt(row["private_cipher"]),
                "config": self.decrypt(row["config_cipher"]),
                "public": json.loads(row["public_data"]),
                "source_id": row["source_id"],
                "revision": row["source_revision"],
            }
            validate_candidate_policy(con, intent["public"])
            key = uuid.uuid4().hex
            now = time.time()
            con.execute(
                "INSERT INTO source_transfers VALUES(?,?,?,?,?,?)",
                (key, actor.user_id, candidate, self.encrypt(intent), "queued", now),
            )
            con.execute(
                """INSERT INTO jobs(id,operation_key,kind,payload,payload_version,state,next_run_at,created_at,updated_at)
                VALUES(?,?,'source_transfer',?,1,'pending',?,?,?)""",
                (key, "transfer:" + key, json.dumps({"id": key}), now, now, now),
            )
            return self.public(
                con.execute(
                    "SELECT * FROM source_transfers WHERE id=?", (key,)
                ).fetchone(),
                con,
            )

    def owned(self, principal, key=None, action=None):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            if actor.role == "child":
                raise PermissionError()
            if key is None:
                return [
                    self.public(r, con)
                    for r in con.execute(
                        "SELECT * FROM source_transfers WHERE user_id=? ORDER BY created_at DESC",
                        (actor.user_id,),
                    )
                ]
            row = con.execute(
                "SELECT * FROM source_transfers WHERE user_id=? AND id=?",
                (actor.user_id, key),
            ).fetchone()
            if not row:
                raise PermissionError()
            if action == "cancel":
                if row["state"] != "queued":
                    raise ValueError("Transfer cannot be cancelled")
                con.execute(
                    "UPDATE jobs SET state='cancelled',lease_until=NULL WHERE id=? AND state NOT IN ('succeeded','failed')",
                    (key,),
                )
                con.execute(
                    "UPDATE source_transfers SET state='cancelled' WHERE id=?", (key,)
                )
            elif action == "retry":
                changed = con.execute(
                    "UPDATE jobs SET state='pending',attempts=0,needs_reconcile=1,next_run_at=? WHERE id=? AND state IN ('failed','retry_wait')",
                    (time.time(), key),
                ).rowcount
                if changed and row["state"] == "failed":
                    con.execute(
                        "UPDATE source_transfers SET state='queued' WHERE id=?", (key,)
                    )
                if not changed:
                    raise ValueError("Transfer unavailable for retry")
            return self.public(
                con.execute(
                    "SELECT * FROM source_transfers WHERE id=?", (key,)
                ).fetchone(),
                con,
            )


class TransferHandler:
    def __init__(self, settings, *, transport=None):
        self.store = TransferStore(settings.database_path)
        self.connections = settings.service_connections
        self.transport = transport

    def load(self, job):
        with self.store.transaction() as con:
            row = con.execute(
                "SELECT t.*,m.role,m.active FROM source_transfers t JOIN members m ON m.id=t.user_id WHERE t.id=?",
                (job["id"],),
            ).fetchone()
            if not row or row["state"] == "cancelled":
                raise TerminalJobError()
            intent = self.store.decrypt(row["intent_cipher"])
            source = con.execute(
                "SELECT * FROM sources WHERE id=?", (intent["source_id"],)
            ).fetchone()
            if not (
                source
                and source["enabled"]
                and source["revision"] == intent["revision"]
                and row["active"]
                and row["role"] in json.loads(source["allowed_roles"])
            ):
                raise TerminalJobError()
            return row["state"], intent

    def save(self, job, intent, state, *, staged=None):
        with self.store.transaction() as con:
            if not con.execute(
                """UPDATE source_transfers SET state=?,intent_cipher=? WHERE id=? AND state!='cancelled'
                    AND EXISTS(SELECT 1 FROM jobs WHERE id=? AND lease_token=? AND state IN ('running','reconciling'))""",
                (
                    state,
                    self.store.encrypt(intent),
                    job["id"],
                    job["id"],
                    job["lease_token"],
                ),
            ).rowcount:
                raise TerminalJobError()
            if staged is not None:
                partial, target = staged
                partial.replace(target)

    def on_terminal_failure(self, job):
        with self.store.transaction() as con:
            con.execute(
                "UPDATE source_transfers SET state='failed' WHERE id=? AND state='queued'",
                (job["id"],),
            )

    def reconcile(self, job):
        state, intent = self.load(job)
        if state in (
            "staged",
            "submitted",
            "downloading",
            "downloaded",
            "download_failed",
            "import_uncertain",
            "import_submitted",
        ):
            return True
        if state == "uncertain":
            if (
                self.sab(intent)
                if intent["public"]["protocol"] == "usenet"
                else self.qbit(intent, add=False)
            ):
                self.save(job, intent, "submitted")
                return True
            return None
        return False

    def metadata(self, intent):
        cfg = intent["config"]
        url = configured_url(cfg["url"], intent["_download_url"])
        auth = (
            (cfg["username"], cfg.get("password", "")) if cfg.get("username") else None
        )
        with (
            httpx.Client(transport=self.transport, timeout=12) as client,
            client.stream(
                "GET",
                url,
                auth=auth,
                headers={"X-Api-Key": cfg["api_key"]} if cfg.get("api_key") else {},
            ) as response,
        ):
            response.raise_for_status()
            result = bytearray()
            for chunk in response.iter_bytes(64 * 1024):
                result.extend(chunk)
                if len(result) > 8 * 1024 * 1024:
                    raise TerminalJobError()
            return bytes(result)

    def sab(self, intent, body=None, job=None, observe=False):
        cfg = self.connections.get("sabnzbd", {})
        if not cfg.get("url") or not cfg.get("api_key"):
            raise TerminalJobError()
        url = cfg["url"].rstrip("/") + "/api"
        with httpx.Client(transport=self.transport, timeout=12) as client:
            params = {"apikey": cfg["api_key"], "output": "json"}
            remote_id = intent.get("nzo_id")
            selector = (
                {"nzo_ids": remote_id}
                if remote_id
                else {"search": intent["remote_name"]}
            )
            for mode in ("queue", "history"):
                response = client.get(
                    url,
                    params={**params, "mode": mode, **selector},
                )
                response.raise_for_status()
                for row in response.json()[mode]["slots"]:
                    matches = (
                        row.get("nzo_id") == remote_id
                        if remote_id
                        else row.get("filename", row.get("name"))
                        in (intent["remote_name"], intent["remote_name"] + ".nzb")
                    )
                    if matches:
                        if observe:
                            status = row.get("status")
                            if mode == "history" and status == "Completed":
                                return ("downloaded", 1.0)
                            if mode == "history" and status == "Failed":
                                return ("download_failed", None)
                            return (
                                ("downloading", float(row["percentage"]) / 100)
                                if mode == "queue" and "percentage" in row
                                else None
                            )
                        return True
            if body is None:
                return False
            self.save(job, intent, "uncertain")
            response = client.post(
                url,
                params={**params, "mode": "addfile", "nzbname": intent["remote_name"]},
                files={
                    "name": (intent["remote_name"] + ".nzb", body, "application/x-nzb")
                },
            )
            response.raise_for_status()
            if response.json().get("status") is False:
                self.save(job, intent, "failed")
                raise TerminalJobError()
            if not response.json().get("status") or not response.json().get("nzo_ids"):
                raise ValueError("Unconfirmed NZB submission")
            intent["nzo_id"] = response.json()["nzo_ids"][0]
            return True

    def qbit(self, intent, *, add, body=None, job=None, observe=False):
        cfg = self.connections.get("qbittorrent", {})
        if not cfg.get("url"):
            raise TerminalJobError()
        with httpx.Client(
            base_url=cfg["url"].rstrip("/") + "/api/v2/",
            transport=self.transport,
            timeout=12,
        ) as client:
            if cfg.get("username"):
                login = client.post(
                    "auth/login",
                    data={
                        "username": cfg["username"],
                        "password": cfg.get("password", ""),
                    },
                )
                login.raise_for_status()
                if login.text.strip() != "Ok.":
                    raise TerminalJobError()
            response = client.get("torrents/info", params={"hashes": intent["hash"]})
            response.raise_for_status()
            for row in response.json():
                if row.get("hash", "").lower() == intent["hash"]:
                    if observe:
                        if row.get("state") in ("error", "missingFiles"):
                            return ("download_failed", None)
                        progress = float(row["progress"])
                        return (
                            "downloaded" if progress == 1 else "downloading",
                            progress,
                        )
                    return True
            if add:
                self.save(job, intent, "uncertain")
                result = (
                    client.post(
                        "torrents/add",
                        files={
                            "torrents": (
                                "item.torrent",
                                body,
                                "application/x-bittorrent",
                            )
                        },
                    )
                    if body is not None
                    else client.post(
                        "torrents/add", data={"urls": intent["_download_url"]}
                    )
                )
                result.raise_for_status()
                if result.text.strip() == "Fails.":
                    self.save(job, intent, "failed")
                    raise TerminalJobError()
                if result.text.strip() != "Ok.":
                    raise ValueError("Unconfirmed submission")
                return True
            return False

    def execute(self, job):
        state, intent = self.load(job)
        if state != "queued":
            raise TerminalJobError()
        protocol = intent["public"]["protocol"]
        if protocol == "usenet":
            body = self.metadata(intent)
            validate_nzb(body)
            intent["remote_name"] = "cinema-" + job["id"]
            self.sab(intent, body, job)
            self.save(job, intent, "submitted")
            return
        if protocol == "torrent" and not intent["_download_url"].startswith("magnet:?"):
            body = self.metadata(intent)
            intent["hash"] = torrent_hash(body)
            self.qbit(intent, add=True, body=body, job=job)
            self.save(job, intent, "submitted")
            return
        if protocol == "torrent":
            intent["hash"] = QBittorrent.infohash(intent["_download_url"])
            self.qbit(intent, add=True, job=job)
            self.save(job, intent, "submitted")
            return
        if protocol not in ("local", "http", "webdav"):
            raise TerminalJobError()
        folder = self.store.path.parent.resolve() / "staging" / job["id"]
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.resolve() != self.store.path.parent.resolve() / "staging" / job["id"]:
            raise TerminalJobError()
        temp = folder / job["lease_token"]
        digest = hashlib.sha256()
        size = 0

        def copy(chunks, mode="xb"):
            nonlocal size
            with temp.open(mode) as out:
                for chunk in chunks:
                    size += len(chunk)
                    if size > 32 * 1024**3:
                        raise TerminalJobError()
                    out.write(chunk)
                    digest.update(chunk)
                out.flush()
                os.fsync(out.fileno())

        try:
            if protocol == "local":
                root = Path(intent["config"]["root"]).resolve(strict=True)
                source = Path(intent["_local_path"])
                if source.resolve(strict=True) != source or not source.is_relative_to(
                    root
                ):
                    raise TerminalJobError()
                with local_stream(root, source) as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise TerminalJobError()
                    copy(iter(lambda: stream.read(1024 * 1024), b""))
            else:
                cfg = intent["config"]
                url = configured_url(cfg["url"], intent["_download_url"])
                auth = (
                    (cfg["username"], cfg.get("password", ""))
                    if cfg.get("username")
                    else None
                )
                headers = {"Accept-Encoding": "identity"}
                previous = intent.get("partial")
                if previous and re.fullmatch("[0-9a-f]{32}", previous):
                    old = folder / previous
                    if (
                        old != temp
                        and old.is_file()
                        and not old.is_symlink()
                        and intent.get("etag")
                    ):
                        with old.open("rb") as stream:
                            copy(iter(lambda: stream.read(1024 * 1024), b""))
                        headers.update(
                            Range=f"bytes={size}-", **{"If-Range": intent["etag"]}
                        )

                def reset_checkpoint():
                    headers.pop("Range", None)
                    headers.pop("If-Range", None)
                    intent.pop("partial", None)
                    intent.pop("etag", None)
                    self.save(job, intent, "queued")
                    temp.unlink(missing_ok=True)

                for attempt in range(2):
                    with (
                        httpx.Client(transport=self.transport, timeout=30) as client,
                        client.stream(
                            "GET", url, auth=auth, headers=headers
                        ) as response,
                    ):
                        if response.status_code == 416 and "Range" in headers:
                            reset_checkpoint()
                            continue
                        response.raise_for_status()
                        expected = None
                        if response.status_code == 206:
                            match = re.fullmatch(
                                r"bytes (\d+)-(\d+)/(\d+)",
                                response.headers.get("content-range", ""),
                            )
                            if (
                                "Range" not in headers
                                or not match
                                or int(match[1]) != size
                                or int(match[2]) + 1 != int(match[3])
                                or response.headers.get("etag") != intent["etag"]
                            ):
                                if "Range" in headers:
                                    reset_checkpoint()
                                    continue
                                raise ValueError("Invalid resume response")
                            expected = int(match[3])
                        elif response.status_code == 200:
                            size = 0
                            digest = hashlib.sha256()
                            temp.unlink(missing_ok=True)
                            if response.headers.get("content-length"):
                                expected = int(response.headers["content-length"])
                        else:
                            raise ValueError("Unexpected source response")
                        etag = response.headers.get("etag", "")
                        if etag.startswith('"') and etag.endswith('"'):
                            intent.update(partial=temp.name, etag=etag)
                            self.save(job, intent, "queued")
                        else:
                            intent.pop("partial", None)
                            intent.pop("etag", None)
                            self.save(job, intent, "queued")
                        if (
                            previous
                            and re.fullmatch("[0-9a-f]{32}", previous)
                            and previous != temp.name
                        ):
                            (folder / previous).unlink(missing_ok=True)
                        copy(response.iter_bytes(64 * 1024), "ab" if size else "wb")
                        if expected is not None and expected != size:
                            raise ValueError("Truncated source response")
                        break
            if not size:
                raise TerminalJobError()
            raw_name = Path(
                intent.get("_local_path")
                or urlsplit(intent.get("_download_url", "")).path
            ).name
            title = re.sub(r"[^\w .()-]", "_", raw_name).strip(". ")[:160] or "media"
            target = folder / title
            intent.update(
                staged_path=str(target), byte_length=size, sha256=digest.hexdigest()
            )
            self.save(job, intent, "staged", staged=(temp, target))
        finally:
            if intent.get("partial") != temp.name:
                temp.unlink(missing_ok=True)


def import_staged(settings, principal, key, identity, episode, *, transport=None):
    from .subscriptions import media_key

    repo = TransferStore(settings.database_path)
    identity = json.loads(media_key(identity))
    tv = identity["kind"] == "tv"
    if identity["provider"] != ("tvdb" if tv else "tmdb") or bool(episode) != tv:
        raise ValueError("Invalid import identity")
    with repo.transaction() as con:
        actor = repo.actor(con, principal)
        if actor.role != "admin":
            raise PermissionError()
        row = con.execute(
            "SELECT * FROM source_transfers WHERE id=?", (key,)
        ).fetchone()
        if not row or row["state"] != "staged":
            raise ValueError("Transfer is unavailable for import")
        intent = repo.decrypt(row["intent_cipher"])
    path = Path(intent["staged_path"])
    folder = repo.path.parent.resolve() / "staging" / key
    if path.resolve(strict=True).parent != folder or not path.is_file():
        raise ValueError("Invalid staged path")
    engine = "sonarr" if tv else "radarr"
    cfg = settings.service_connections.get(engine, {})
    if not cfg.get("url") or not cfg.get("api_key"):
        raise ValueError("Importer unavailable")
    with httpx.Client(
        base_url=cfg["url"].rstrip("/") + "/api/v3/",
        transport=transport,
        timeout=15,
        headers={"X-Api-Key": cfg["api_key"]},
    ) as client:
        candidates = client.get(
            "manualimport",
            params={"folder": str(folder), "filterExistingFiles": "true"},
        )
        candidates.raise_for_status()
        entity = "series" if tv else "movie"
        matches = [
            r
            for r in candidates.json()
            if r.get("path") == str(path)
            and not r.get("rejections")
            and str((r.get(entity) or {}).get("tvdbId" if tv else "tmdbId"))
            == identity["external_id"]
        ]
        if len(matches) != 1:
            raise ValueError("Importer did not identify a unique matching file")
        item = matches[0]
        file = {k: item[k] for k in ("path", "quality", "languages") if k in item}
        file[entity + "Id"] = item[entity]["id"]
        if tv:
            eps = item.get("episodes") or []
            if (
                len(eps) != 1
                or eps[0].get("seriesId") != file["seriesId"]
                or eps[0].get("seasonNumber") != episode["season"]
                or eps[0].get("episodeNumber") != episode["episode"]
                or episode["order"] != "aired"
            ):
                raise ValueError("Importer episode identity mismatch")
            file["episodeIds"] = [eps[0]["id"]]
        with repo.transaction() as con:
            if repo.actor(con, principal).role != "admin":
                raise PermissionError()
            if not con.execute(
                "UPDATE source_transfers SET state='import_uncertain' WHERE id=? AND state='staged'",
                (key,),
            ).rowcount:
                raise ValueError("Import already attempted")
        result = client.post(
            "command",
            json={"name": "ManualImport", "importMode": "copy", "files": [file]},
        )
        result.raise_for_status()
        command = result.json()["id"]
        if type(command) is not int or command <= 0:
            raise ValueError("Unconfirmed import command")
        with repo.transaction() as con:
            intent.update(import_command=command, import_engine=engine)
            changed = con.execute(
                "UPDATE source_transfers SET intent_cipher=?,state='import_submitted' WHERE id=? AND state='import_uncertain'",
                (repo.encrypt(intent), key),
            ).rowcount
            if not changed:
                raise ValueError("Transfer changed during import")
    return {"id": key, "state": "import_submitted"}


def refresh_transfers(settings, *, transport=None):
    handler = TransferHandler(settings, transport=transport)
    store = handler.store
    with store.transaction() as con:
        rows = con.execute(
            "SELECT id,state,intent_cipher FROM source_transfers WHERE state IN ('submitted','downloading')"
        ).fetchall()
    updated = 0
    for row in rows:
        intent = store.decrypt(row["intent_cipher"])
        try:
            facts = (
                handler.sab(intent, observe=True)
                if intent["public"]["protocol"] == "usenet"
                else handler.qbit(intent, add=False, observe=True)
            )
            if not facts:
                continue
            state, progress = facts
            if progress is not None:
                if not 0 <= progress <= 1:
                    continue
                intent["progress"] = progress
            with store.transaction() as con:
                updated += con.execute(
                    "UPDATE source_transfers SET state=?,intent_cipher=? WHERE id=? AND state=? AND intent_cipher=?",
                    (
                        state,
                        store.encrypt(intent),
                        row["id"],
                        row["state"],
                        row["intent_cipher"],
                    ),
                ).rowcount
        except (httpx.HTTPError, ValueError, KeyError, TypeError, TerminalJobError):
            continue
    return updated
