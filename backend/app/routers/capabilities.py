"""Implemented capabilities are distinct from configured or verified environments."""

from fastapi import APIRouter, Depends
from ..auth import Principal
from ..config import current_settings, Settings
from ..db import MIGRATIONS
from ..push import capabilities as push_flags
from .auth import resolve_request

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


@router.get("/version")
def version():
    return {
        "api_version": "v1",
        "product_version": "0.2.0",
        "schema_version": len(list(MIGRATIONS.glob("*.sql"))),
    }


@router.get("/capabilities")
def capabilities(actor: Principal = Depends(resolve_request)):
    settings = current_settings.get() or Settings.from_env()
    return {
        "api_version": "v1",
        "product_version": "0.2.0",
        "schema_version": len(list(MIGRATIONS.glob("*.sql"))),
        "implemented": {
            "family_identity": True,
            "scoped_requests": True,
            "persistent_worker": True,
            "source_aggregation": True,
            "controlled_playback": True,
            "offline_grants": True,
            "backup_restore": True,
        },
        "source_types": [
            "prowlarr",
            "jackett",
            "torznab",
            "newznab",
            "webdav",
            "local",
            "manual",
        ],
        "engines": {
            "sonarr": ["tvdb", "aired_episodes", "seasons", "future"],
            "radarr": ["tmdb"],
            "holyarrs": ["capability_probe_only"],
            "qbittorrent": ["v4", "v5"],
            "sabnzbd": ["nzb"],
        },
        "configured": {
            name: bool(value.get("url"))
            for name, value in settings.service_connections.items()
        },
        "push": push_flags(),
        "offline_grant_ttl_seconds": settings.offline_grant_ttl_seconds,
        "environment_verified": False,
    }
