"""Validated application settings and request-local configuration."""

import os
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Settings:
    database_path: Path
    cinema_token: str = field(repr=False)
    service_connections: dict = field(default_factory=dict, repr=False)
    worker_poll_seconds: float = 2
    session_ttl: int = 86400
    offline_grant_ttl_seconds: int = 259200

    def __post_init__(self):
        object.__setattr__(self, "database_path", Path(self.database_path))
        if len(self.cinema_token) < 24:
            raise ValueError("CINEMA_TOKEN must contain at least 24 characters")
        if self.worker_poll_seconds <= 0 or self.session_ttl <= 0:
            raise ValueError("Intervals must be positive")
        if not 3600 <= self.offline_grant_ttl_seconds <= 604800:
            raise ValueError("Offline TTL outside supported range")

    @classmethod
    def from_env(cls):
        names = (
            "sonarr",
            "radarr",
            "prowlarr",
            "qbittorrent",
            "jellyfin",
            "holyarrs",
            "sabnzbd",
        )
        return cls(
            Path(os.getenv("CINEMA_DATA", "./data")) / "cinema.sqlite",
            os.getenv("CINEMA_TOKEN", ""),
            {
                name: {
                    key: os.getenv(name.upper() + "_" + key.upper(), "")
                    for key in (
                        "url",
                        "api_key",
                        "username",
                        "password",
                        "user_id",
                        "public_url",
                        "quality_profile_id",
                        "root_folder_path",
                        "category",
                    )
                }
                for name in names
            },
            worker_poll_seconds=float(os.getenv("CINEMA_WORKER_POLL_SECONDS", "2")),
            session_ttl=int(os.getenv("CINEMA_SESSION_TTL", "86400")),
            offline_grant_ttl_seconds=int(os.getenv("CINEMA_OFFLINE_TTL", "259200")),
        )


current_settings: ContextVar[Optional[Settings]] = ContextVar(
    "cinema_settings", default=None
)
