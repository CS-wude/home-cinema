"""Stable transport errors, shared by versioned clients."""

from pydantic import BaseModel


class ApiError(BaseModel):
    code: str
    message: str
    retryable: bool


class ErrorEnvelope(BaseModel):
    error: ApiError


# Shared public DTOs consumed by Web and native clients through OpenAPI.
from typing import Literal, Any


class MediaIdentity(BaseModel):
    kind: Literal["tv", "movie"]
    provider: Literal["tvdb", "tmdb"]
    external_id: str


class EpisodeKey(BaseModel):
    media_key: MediaIdentity
    season: int
    episode: int
    order: Literal["aired", "dvd", "absolute"] = "aired"


class FamilyRequestRecord(BaseModel):
    id: str
    requester_id: str
    media_key: MediaIdentity
    scope: dict[str, Any]
    title: str
    status: Literal["pending", "approved", "rejected", "cancelled"]
    revision: int
    created_at: float
    task_id: str | None = None
    policy_id: str | None = None
    policy_snapshot: dict[str, Any] | None = None


class SubscriptionRecord(BaseModel):
    id: str
    user_id: str
    media_key: MediaIdentity
    scope: dict[str, Any]
    title: str
    active: bool
    revision: int
    future_since: float | None = None
    policy_id: str | None = None
    policy_snapshot: dict[str, Any] | None = None


class CalendarItem(BaseModel):
    media_key: MediaIdentity
    title: str
    episode_title: str
    season: int | None
    episode: int | None
    air_time_utc: str | None
    air_date_local: str | None
    timezone_known: bool
    has_file: bool


class FavoriteRecord(BaseModel):
    media_key: str
    title: str
    created_at: float


class NotificationPreferences(BaseModel):
    enabled: bool
    quiet_start: int | None
    quiet_end: int | None
    timezone: str
    email_configured: bool
    webhook_configured: bool


class NotificationRecord(BaseModel):
    id: str
    sequence: int
    kind: str
    aggregate_id: str
    created_at: float
    read: bool


class OfflineGrant(BaseModel):
    id: str
    item_id: str
    device_id: str
    state: Literal["preparing", "ready", "failed", "expired", "revoked"]
    expires_at: float
    created_at: float
    byte_length: int | None
    content_hash: str | None
    error_code: str | None
    download_path: str | None


class ProgressRecord(BaseModel):
    user_id: str
    item_id: str
    session_id: str
    sequence: int
    position_ticks: int
    duration_ticks: int
    finished: bool
    session_started: str
    updated_at: float


class Snapshot(BaseModel):
    id: str
    media_key: MediaIdentity
    title: str
    scope: dict[str, Any]
    state: str
    label: str
    message: str = ""
    progress: float | None = None
    engine_state: str = "unknown"
    downloaded: bool | None = None
    imported: bool | None = None
    scanned: bool | None = None
    playback_capability: Literal["unknown", "eligible", "unavailable"] = "unknown"
    observed_at: float | None
    stale: bool
    media_item_id: str | None = None
    media_kind: str | None = None
    availability_observed_at: float | None = None
    availability_stale: bool = True
    file_count: int | None = None
    queue_count: int | None = None


class TaskRecord(BaseModel):
    id: str
    kind: str
    state: Literal[
        "pending",
        "running",
        "reconciling",
        "retry_wait",
        "succeeded",
        "failed",
        "cancelled",
    ]
    attempts: int
    error_code: str | None
    needs_reconcile: bool
    version: str
    can_retry: bool
    created_at: float
    updated_at: float


class SourceSummary(BaseModel):
    id: str
    name: str
    type: str
    revision: int
    enabled: bool
    allowed_roles: list[str]


class SourceChange(BaseModel):
    id: str
    name: str
    type: str
    revision: int


class SearchCandidate(BaseModel):
    candidate_id: str
    source_id: str
    title: str
    size: int
    seeders: int
    protocol: str = "unknown"
    published_at: str | None = None
    languages: list[str] | None = None
    subtitle_languages: list[str] | None = None
    resolution: str | None = None
    policy_id: str | None = None
    policy_digest: str | None = None
    sources: list[str] | None = None


class SourceError(BaseModel):
    source_id: str
    code: str
    message: str


class SearchPage(BaseModel):
    items: list[SearchCandidate]
    source_errors: list[SourceError]
    partial: bool
    next_cursor: str | None


class TransferRecord(BaseModel):
    id: str
    candidate_id: str
    state: str
    created_at: float
    can_retry: bool
    byte_length: int | None = None
    sha256: str | None = None
    progress: float | None = None
