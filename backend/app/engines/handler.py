"""Resolve current household intent for a durable subscription task."""

from copy import copy
import asyncio
import json
from contextlib import nullcontext

from ..subscriptions import FamilyStore, media_key
from .base import (
    MediaKey,
    SubscriptionScope,
    TerminalEngineError,
    UnsupportedEngineOperation,
)
from .radarr import Radarr
from .sonarr import Sonarr
from .search import SearchCommands


class SyncSubscriptionHandler:
    def __init__(self, store: FamilyStore, *, sonarr=None, radarr=None):
        self.store = store
        self.search = SearchCommands(store)
        self.engines = {"tv": sonarr or Sonarr(), "movie": radarr or Radarr()}

    def context(self, job):
        try:
            payload = json.loads(job["payload"])
            data = payload["media_key"]
            identity = media_key(data)
            key = MediaKey(data["kind"], data["provider"], int(data["external_id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise TerminalEngineError(
                "Invalid subscription task media identity"
            ) from exc
        intents, profiles = self.store.desired_state(data)
        scope = SubscriptionScope.from_intents(intents)
        adapter = self.engines[key.kind]
        if len(profiles) > 1:
            raise TerminalEngineError("Conflicting household quality profiles")
        if profiles:
            adapter = copy(adapter)
            adapter.explicit_profile = next(iter(profiles))
            adapter.quality_profile = adapter.explicit_profile
        elif scope.active and isinstance(adapter, (Radarr, Sonarr)):
            fallback = adapter.configure("quality_profile_id", adapter.quality_profile)
            if str(fallback).isdigit() and int(fallback) > 0:
                adapter = copy(adapter)
                adapter.owned_default_profile = int(fallback)
        wants_search = payload.get("search_scope", True) is not None
        return adapter, key, scope, identity, job["operation_key"], wants_search

    def assign(self, identity, adapter, *, active):
        with self.store.transaction() as con:
            existing = con.execute(
                "SELECT engine FROM engine_assignments WHERE media_key=?", (identity,)
            ).fetchone()
            if existing:
                if existing["engine"] != adapter.name:
                    raise UnsupportedEngineOperation(
                        "Engine reassignment requires an explicit migration"
                    )
            elif active:
                con.execute(
                    "INSERT INTO engine_assignments(media_key,engine) VALUES(?,?)",
                    (identity, adapter.name),
                )

    def context_for_run(self, job):
        adapter, key, scope, identity, operation, wants_search = self.context(job)
        adapter.validate(key, scope)
        self.assign(identity, adapter, active=scope.active)
        return adapter, key, scope, identity, operation, wants_search

    def approved_scope(self, identity, operation, *, transaction=None):
        parts = operation.split(":")
        if len(parts) != 3 or parts[0] != "request" or parts[2] != "approve":
            return None
        context = (
            self.store.transaction()
            if transaction is None
            else nullcontext(transaction)
        )
        with context as con:
            row = con.execute(
                """SELECT r.scope FROM media_requests r
                   JOIN jobs j ON j.id=r.task_id
                   JOIN subscriptions s ON r.requester_id=s.user_id
                       AND r.media_key=s.media_key AND r.scope=s.scope
                   JOIN members m ON s.user_id=m.id
                   WHERE r.id=? AND r.media_key=? AND r.status='approved'
                       AND s.active=1 AND m.active=1 AND j.operation_key=?
                       AND (
                           json_extract(j.payload,'$.search_subscription_revision')=s.revision
                           OR (
                               json_type(j.payload,'$.search_subscription_revision') IS NULL
                               AND NOT EXISTS (
                                   SELECT 1 FROM jobs changed
                                   WHERE changed.created_at >= j.created_at
                                     AND changed.operation_key LIKE 'subscription:' || s.id || ':cancel:%'
                               )
                               AND NOT EXISTS (
                                   SELECT 1 FROM media_requests newer
                                   JOIN jobs activation ON activation.id=newer.task_id
                                   WHERE newer.requester_id=r.requester_id AND newer.media_key=r.media_key
                                     AND newer.id<>r.id AND activation.created_at >= j.created_at
                               )
                           )
                       )""",
                (parts[1], identity, operation),
            ).fetchone()
        if row:
            intent = json.loads(row["scope"])
            if intent["mode"] != "future":
                return SubscriptionScope.from_intents([intent])
        return None

    async def search_payload(self, adapter, key, scope, identity, operation):
        approved = self.approved_scope(identity, operation)
        if approved is None or not scope.active:
            return None
        record = await adapter.find(key)
        if record is None:
            return None
        tag = await adapter.tags()
        if tag is not None and tag in record.get("tags", []):
            return await adapter.search_payload(record, scope, approved)
        return None

    async def apply(self, adapter, key, scope, identity, operation, wants_search):
        reference = await adapter.apply_subscription(key, scope, operation)
        if self.search.get(operation) is not None:
            if await self.search.reconcile(adapter, operation) is None:
                raise ConnectionError("Search command acceptance is unconfirmed")
        elif reference.owned and wants_search:
            payload = await self.search_payload(
                adapter, key, scope, identity, operation
            )
            if payload:
                await self.search.dispatch(
                    adapter,
                    operation,
                    payload,
                    authorized=lambda con: self.approved_scope(
                        identity, operation, transaction=con
                    )
                    is not None,
                )
        return reference

    def execute(self, job):
        return asyncio.run(self.apply(*self.context_for_run(job)))

    async def check(self, adapter, key, scope, identity, operation, wants_search):
        converged = await adapter.reconcile(operation, key, scope)
        if not converged:
            return converged
        if self.search.get(operation) is not None:
            return await self.search.reconcile(adapter, operation)
        return not wants_search or not await self.search_payload(
            adapter, key, scope, identity, operation
        )

    def reconcile(self, job):
        return asyncio.run(self.check(*self.context_for_run(job)))
