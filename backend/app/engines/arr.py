"""Shared Sonarr/Radarr identity, ownership, creation and reconciliation."""

import os

from .. import components
from .base import (
    EngineClient,
    EngineReference,
    EngineValidationError,
    MediaKey,
    SubscriptionScope,
    TerminalEngineError,
    UnownedEngineRecord,
    UnsupportedEngineOperation,
)


class Arr(EngineClient):
    prefix = "/api/v3"
    owned_default_profile = None
    explicit_profile = None
    ownership_tag = "home-cinema"

    def __init__(self, *, call=None, quality_profile=None, root_folder=None):
        super().__init__(call=call)
        self.quality_profile = quality_profile
        self.root_folder = root_folder

    async def api(self, suffix, method="GET", payload=None, params=None):
        if self.uses_default_transport and not components.setting(self.name, "api_key"):
            raise TerminalEngineError("Engine API key is required")
        return await self.request(self.prefix + suffix, method, payload, params)

    def validate(self, key, scope):
        if (
            key.kind != self.kind
            or key.provider != self.provider
            or type(key.external_id) is not int
            or key.external_id <= 0
        ):
            raise UnsupportedEngineOperation(
                "Engine does not support this media identity"
            )

    def configure(self, name, override):
        if override is not None:
            return override
        return components.setting(
            self.name, name, os.getenv(f"{self.name.upper()}_{name.upper()}", "")
        )

    async def tags(self):
        matches = [
            tag for tag in await self.api("/tag") if tag["label"] == self.ownership_tag
        ]
        if len(matches) > 1:
            raise TerminalEngineError("Ownership tag is ambiguous")
        return matches[0]["id"] if matches else None

    async def find(self, key):
        records = await self.api(
            "/" + self.entity, params={self.identity: key.external_id}
        )
        if not isinstance(records, list):
            raise ConnectionError("Unexpected engine library response")
        matches = [row for row in records if row.get(self.identity) == key.external_id]
        if len(matches) > 1:
            raise TerminalEngineError("External media identity is ambiguous")
        return matches[0] if matches else None

    async def add(self, key, scope):
        quality_profile = self.configure("quality_profile_id", self.quality_profile)
        root_folder = self.configure("root_folder_path", self.root_folder)
        if (
            not str(quality_profile).isdigit()
            or int(quality_profile) <= 0
            or not root_folder
        ):
            raise TerminalEngineError(
                "Quality profile and root folder must be explicitly configured"
            )
        quality_profile = int(quality_profile)
        if not any(
            row.get("id") == quality_profile
            for row in await self.api("/qualityprofile")
        ):
            raise TerminalEngineError("Configured quality profile is unavailable")
        if not any(
            row.get("path") == root_folder for row in await self.api("/rootfolder")
        ):
            raise TerminalEngineError("Configured root folder is unavailable")
        candidate = await self.lookup(key)
        tag = await self.tags()
        if tag is None:
            try:
                tag = (await self.api("/tag", "POST", {"label": self.ownership_tag}))[
                    "id"
                ]
            except EngineValidationError:
                tag = await self.tags()
                if tag is None:
                    raise
        payload = {
            **candidate,
            "qualityProfileId": quality_profile,
            "rootFolderPath": root_folder,
            "tags": [tag],
            **self.create_options(scope),
        }
        try:
            return await self.api("/" + self.entity, "POST", payload)
        except EngineValidationError:
            record = await self.find(key)
            if record is None:
                raise
            return record

    async def apply_subscription(
        self, key: MediaKey, scope: SubscriptionScope, operation_key: str
    ) -> EngineReference:
        self.validate(key, scope)
        record = await self.find(key)
        if record is None and not scope.active:
            return EngineReference(self.name, None, False)
        if record is None:
            record = await self.add(key, scope)
        tag = await self.tags()
        owned = tag is not None and tag in record.get("tags", [])
        desired_profile = self.explicit_profile or (
            self.owned_default_profile if owned else None
        )
        profile_changed = (
            scope.active
            and desired_profile is not None
            and record.get("qualityProfileId") != desired_profile
        )
        if profile_changed:
            if not owned:
                raise UnownedEngineRecord(
                    "Requested profile differs on manual library record"
                )
            if not any(
                row.get("id") == desired_profile
                for row in await self.api("/qualityprofile")
            ):
                raise TerminalEngineError("Requested quality profile unavailable")
            record = {**record, "qualityProfileId": desired_profile}
        changes = (
            await self.changes(record, scope, narrow=owned)
            if owned or scope.active
            else []
        )
        if not owned and changes:
            raise UnownedEngineRecord(
                "Requested monitoring requires administrator approval for a manual record"
            )
        entity_path = f"/{self.entity}/{record['id']}"
        if profile_changed and all(path != entity_path for path, _ in changes):
            changes.insert(0, (entity_path, record))
        for path, payload in changes:
            await self.api(path, "PUT", payload)
        return EngineReference(self.name, record["id"], owned)

    async def reconcile(
        self, operation_key: str, key: MediaKey, scope: SubscriptionScope
    ) -> bool:
        self.validate(key, scope)
        record = await self.find(key)
        if record is None:
            return not scope.active
        tag = await self.tags()
        owned = tag is not None and tag in record.get("tags", [])
        desired_profile = self.explicit_profile or (
            self.owned_default_profile if owned else None
        )
        if (
            scope.active
            and desired_profile is not None
            and record.get("qualityProfileId") != desired_profile
        ):
            if tag is None or tag not in record.get("tags", []):
                raise UnownedEngineRecord(
                    "Requested profile differs on manual library record"
                )
            return False
        if tag is None or tag not in record.get("tags", []):
            if scope.active and await self.changes(record, scope, narrow=False):
                raise UnownedEngineRecord(
                    "Requested monitoring changes a manual record"
                )
            return True
        return not await self.changes(record, scope)
