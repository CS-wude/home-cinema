"""Subscription intent and the contract for convergent engine updates."""

from dataclasses import dataclass
from typing import Iterable, Optional, Protocol

import httpx
from fastapi import HTTPException

from .. import components
from ..worker import TerminalJobError


class TerminalEngineError(TerminalJobError):
    code = "engine_configuration"


class UnsupportedEngineOperation(TerminalEngineError):
    code = "engine_unsupported"


class EngineRateLimited(ConnectionError):
    """The engine responded with HTTP 429 and did not accept the operation."""


class EngineValidationError(TerminalEngineError):
    code = "engine_validation"


class UnownedEngineRecord(TerminalEngineError):
    code = "engine_manual_ownership"


@dataclass(frozen=True)
class MediaKey:
    kind: str
    provider: str
    external_id: int


@dataclass(frozen=True)
class SubscriptionScope:
    all_regular: bool = False
    future: bool = False
    seasons: frozenset[int] = frozenset()
    episodes: frozenset[tuple[int, int]] = frozenset()
    future_since: Optional[float] = None

    @classmethod
    def from_intents(cls, intents: Iterable[dict]):
        modes, seasons, episodes = set(), set(), set()
        future_boundaries = []
        for intent in intents:
            mode = intent["mode"]
            modes.add(mode)
            if mode == "seasons":
                seasons.update(intent["seasons"])
            elif mode == "episodes":
                for episode in intent["episodes"]:
                    if episode["order"] != "aired":
                        raise UnsupportedEngineOperation(
                            "Only aired episode order is supported"
                        )
                    episodes.add((episode["season"], episode["episode"]))
            elif mode == "future":
                boundary = intent.get("future_since")
                if type(boundary) not in (float, int):
                    raise UnsupportedEngineOperation(
                        "Future episodes require a persisted request date"
                    )
                future_boundaries.append(boundary)
            elif mode != "all_regular":
                raise UnsupportedEngineOperation("Unknown subscription scope")
        return cls(
            "all_regular" in modes,
            "future" in modes,
            frozenset(seasons),
            frozenset(episodes),
            min(future_boundaries, default=None),
        )

    @property
    def active(self):
        return bool(self.all_regular or self.future or self.seasons or self.episodes)


@dataclass(frozen=True)
class EngineReference:
    engine: str
    external_id: Optional[int]
    owned: bool


class EngineAdapter(Protocol):
    async def capabilities(self) -> set[str]: ...

    async def apply_subscription(
        self, key: MediaKey, scope: SubscriptionScope, operation_key: str
    ) -> EngineReference: ...

    async def reconcile(
        self, operation_key: str, key: MediaKey, scope: SubscriptionScope
    ) -> Optional[bool]: ...


class EngineClient:
    name: str

    def __init__(self, *, call=None):
        self.call = call or components.call
        self.uses_default_transport = call is None

    async def request(self, path, method="GET", payload=None, params=None):
        try:
            return await self.call(self.name, path, method, payload, params)
        except HTTPException as exc:
            remote_error = exc.__cause__ or exc.__context__
            status = (
                remote_error.response.status_code
                if isinstance(remote_error, httpx.HTTPStatusError)
                else exc.status_code
            )
            if status == 429:
                raise EngineRateLimited("Engine rate limited the request") from exc
            if status in (405, 501):
                raise UnsupportedEngineOperation(
                    "Engine does not support this operation"
                ) from exc
            if status in (400, 415, 422):
                raise EngineValidationError(
                    "Engine rejected the request parameters"
                ) from exc
            if status in (401, 403):
                raise TerminalEngineError(
                    "Engine authentication or permission check failed"
                ) from exc
            if (
                exc.status_code == 503
                and status == exc.status_code
                and remote_error is None
            ):
                raise TerminalEngineError("Engine URL is missing or invalid") from exc
            if status == 504:
                raise TimeoutError("Engine response timed out") from exc
            raise ConnectionError(
                "Engine rejected the request or is unavailable"
            ) from exc
