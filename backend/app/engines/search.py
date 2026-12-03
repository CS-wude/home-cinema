"""Durable submission of Arr search commands without replaying ambiguous writes."""

import json
import time
from contextlib import closing
from datetime import datetime

from ..db import connect
from .base import EngineRateLimited, TerminalEngineError


class SearchCommands:
    coverage_seconds = 3600
    command_ids = {"EpisodeSearch": "episodeIds", "MoviesSearch": "movieIds"}

    def __init__(self, store):
        self.store = store

    def get(self, operation):
        with closing(connect(self.store.path)) as con:
            return con.execute(
                "SELECT * FROM engine_search_commands WHERE operation_key=?",
                (operation,),
            ).fetchone()

    def accept(self, operation, command_id):
        if type(command_id) is not int or command_id <= 0:
            raise ConnectionError("Search command ID was missing")
        with self.store.transaction() as con:
            con.execute(
                "UPDATE engine_search_commands SET remote_id=? WHERE operation_key=? AND remote_id IS NULL",
                (command_id, operation),
            )

    async def active_older_commands(self, adapter, name, id_field, wanted, cutoff):
        with closing(connect(self.store.path)) as con:
            older = con.execute(
                """SELECT payload,remote_id FROM engine_search_commands
                   WHERE engine=? AND started_at<? AND remote_id IS NOT NULL
                       AND json_extract(payload,'$.name')=?""",
                (adapter.name, cutoff, name),
            ).fetchall()
        candidates = {
            row["remote_id"]
            for row in older
            if wanted.intersection(json.loads(row["payload"])[id_field])
        }
        if not candidates:
            return set()
        commands = await adapter.api("/command")
        if not isinstance(commands, list):
            raise ConnectionError("Unexpected engine command queue response")
        return {
            command["id"]
            for command in commands
            if command.get("id") in candidates
            and command.get("status") in ("queued", "started")
        }

    async def dispatch(self, adapter, operation, payload, *, authorized=None):
        name = payload["name"]
        id_field = self.command_ids[name]
        wanted = set(payload[id_field])
        cutoff = time.time() - self.coverage_seconds
        active_older = await self.active_older_commands(
            adapter, name, id_field, wanted, cutoff
        )
        with self.store.transaction() as con:
            existing = con.execute(
                "SELECT 1 FROM engine_search_commands WHERE operation_key=?",
                (operation,),
            ).fetchone()
            if existing is None:
                if authorized is not None and not authorized(con):
                    return True
                started_at = time.time()
                covered = set()
                pending = set()
                peers = con.execute(
                    """SELECT operation_key,payload,remote_id,started_at FROM engine_search_commands
                       WHERE engine=? AND json_extract(payload,'$.name')=?""",
                    (adapter.name, name),
                )
                for peer in peers:
                    if (
                        peer["started_at"] < cutoff
                        and peer["remote_id"] is not None
                        and peer["remote_id"] not in active_older
                    ):
                        continue
                    shared = wanted.intersection(json.loads(peer["payload"])[id_field])
                    if shared and peer["remote_id"] is None:
                        pending.add(peer["operation_key"])
                    covered.update(shared)
                if wanted <= covered and not pending:
                    return True
                payload = {**payload, id_field: sorted(wanted - covered)}
                journal_payload = {**payload, "pending_operations": sorted(pending)}
                con.execute(
                    "INSERT INTO engine_search_commands(operation_key,engine,payload,started_at) VALUES(?,?,?,?)",
                    (operation, adapter.name, json.dumps(journal_payload), started_at),
                )
        if existing is None and payload[id_field]:
            try:
                command = await adapter.api("/command", "POST", payload)
            except (EngineRateLimited, TerminalEngineError):
                with self.store.transaction() as con:
                    con.execute(
                        "DELETE FROM engine_search_commands WHERE operation_key=? AND remote_id IS NULL",
                        (operation,),
                    )
                raise
            self.accept(operation, command.get("id"))
            if not pending:
                return True
        result = await self.reconcile(adapter, operation)
        if result is None:
            raise ConnectionError("Search command acceptance is unconfirmed")
        return result

    async def reconcile(self, adapter, operation):
        entry = self.get(operation)
        if entry is None:
            return False
        payload = json.loads(entry["payload"])
        pending = payload.pop("pending_operations", [])
        if not await self.reconcile_command(adapter, entry, payload):
            return None
        for peer_operation in pending:
            peer = self.get(peer_operation)
            if peer is None:
                return None
            command = json.loads(peer["payload"])
            command.pop("pending_operations", None)
            if not await self.reconcile_command(adapter, peer, command):
                return None
        return True

    async def reconcile_command(self, adapter, entry, expected):
        if entry["engine"] != adapter.name:
            return None
        id_field = self.command_ids[expected["name"]]
        if entry["remote_id"] is not None or not expected[id_field]:
            return True

        commands = await adapter.api("/command")
        if not isinstance(commands, list):
            raise ConnectionError("Unexpected engine command queue response")
        for command in commands:
            if command.get("name") != expected["name"] or not command.get("queued"):
                continue
            queued = datetime.fromisoformat(command["queued"].replace("Z", "+00:00"))
            if queued.timestamp() < entry["started_at"]:
                continue
            body = command.get("body") or {}
            if all(
                body.get(key) == value
                for key, value in expected.items()
                if key != "name"
            ):
                self.accept(entry["operation_key"], command.get("id"))
                return True
        # The queue is pruned and the original HTTP handler may still be running.
        return None
