"""Calendar projection of a member's subscriptions; no global library enumeration."""

import json
from datetime import timezone, datetime
from .auth import authorize_media
from .routers import legacy


async def calendar_for(store, principal, start, end):
    if (
        start.tzinfo is None
        or end.tzinfo is None
        or not 0 < (end - start).total_seconds() <= 31 * 86400
    ):
        raise ValueError("Use an aware date interval of at most 31 days")
    with store.transaction() as con:
        actor = store.actor(con, principal)
        allowed = {}
        for row in con.execute(
            "SELECT subscriptions.media_key,subscriptions.scope,subscriptions.future_since,media_catalog.rating FROM subscriptions JOIN media_catalog USING(media_key) WHERE user_id=? AND active=1",
            (actor.user_id,),
        ):
            key = json.loads(row["media_key"])
            if key["kind"] != "tv" or key["provider"] != "tvdb":
                continue
            try:
                authorize_media(actor, rating=row["rating"])
            except PermissionError:
                continue
            allowed[int(key["external_id"])] = (
                key,
                json.loads(row["scope"]),
                row["future_since"],
            )
    if not allowed:
        return []
    entries = await legacy.call(
        "sonarr",
        "/api/v3/calendar",
        params={
            "start": start.astimezone(timezone.utc).isoformat(),
            "end": end.astimezone(timezone.utc).isoformat(),
            "includeSeries": "true",
            "unmonitored": "true",
        },
    )
    result = []
    for item in entries:
        series = item.get("series") or {}
        match = allowed.get(series.get("tvdbId"))
        if match is None:
            continue
        key, scope, boundary = match
        season, episode = item.get("seasonNumber"), item.get("episodeNumber")
        mode = scope["mode"]
        if mode == "all_regular" and (type(season) != int or season < 1):
            continue
        if mode == "seasons" and season not in scope["seasons"]:
            continue
        if mode == "episodes" and not any(
            e["season"] == season and e["episode"] == episode and e["order"] == "aired"
            for e in scope["episodes"]
        ):
            continue
        if mode == "future":
            try:
                air = datetime.fromisoformat(
                    item.get("airDateUtc", "").replace("Z", "+00:00")
                )
                if air.tzinfo is None or boundary is None or air.timestamp() < boundary:
                    continue
            except (ValueError, TypeError):
                continue
        result.append(
            {
                "media_key": key,
                "title": series.get("title", ""),
                "episode_title": item.get("title", ""),
                "season": item.get("seasonNumber"),
                "episode": item.get("episodeNumber"),
                "air_time_utc": item.get("airDateUtc"),
                "air_date_local": item.get("airDate"),
                "timezone_known": bool(item.get("airDateUtc")),
                "has_file": bool(item.get("hasFile")),
            }
        )
    return result
