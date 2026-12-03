"""Sonarr v3 series, season and aired-episode monitoring."""

from datetime import datetime, timezone

from .arr import Arr
from .base import TerminalEngineError, UnsupportedEngineOperation


class Sonarr(Arr):
    name, kind, entity = "sonarr", "tv", "series"
    provider, identity = "tvdb", "tvdbId"

    async def capabilities(self):
        return {"all_regular", "future", "seasons", "aired_episodes", "unmonitor"}

    def validate(self, key, scope):
        super().validate(key, scope)
        if scope.future and scope.future_since is None:
            raise UnsupportedEngineOperation(
                "Future episodes require a persisted request date"
            )

    async def lookup(self, key):
        rows = await self.api(
            "/series/lookup", params={"term": f"tvdb:{key.external_id}"}
        )
        matches = [row for row in rows if row.get("tvdbId") == key.external_id]
        if len(matches) != 1:
            raise TerminalEngineError(
                "Series lookup did not return a unique TVDB identity"
            )
        return matches[0]

    @staticmethod
    def create_options(scope):
        return {
            "monitored": False,
            "seasonFolder": True,
            "monitorNewItems": "none",
            "addOptions": {"monitor": "none", "searchForMissingEpisodes": False},
        }

    @staticmethod
    def select_episode(scope, episode):
        season = episode["seasonNumber"]
        number = episode["episodeNumber"]
        if season in scope.seasons or (season, number) in scope.episodes:
            return True
        if season == 0:
            return False
        if scope.all_regular:
            return True
        if not scope.future:
            return False
        air_date = episode.get("airDateUtc")
        if not air_date:
            return True
        air_at = datetime.fromisoformat(air_date.replace("Z", "+00:00"))
        if scope.future_since is None:
            raise UnsupportedEngineOperation(
                "Future episodes require a persisted request date"
            )
        boundary = datetime.fromtimestamp(scope.future_since, timezone.utc)
        return air_at >= boundary

    async def search_payload(self, record, scope, approved):
        if not (approved.all_regular or approved.seasons or approved.episodes):
            return None
        episodes = await self.api("/episode", params={"seriesId": record["id"]})
        now = datetime.now(timezone.utc)
        missing = sorted(
            episode["id"]
            for episode in episodes
            if episode.get("hasFile") is False
            and episode["monitored"]
            and episode.get("airDateUtc")
            and datetime.fromisoformat(episode["airDateUtc"].replace("Z", "+00:00"))
            <= now
            and self.select_episode(scope, episode)
            and self.select_episode(approved, episode)
        )
        if missing:
            return {"name": "EpisodeSearch", "episodeIds": missing}
        return None

    async def changes(self, record, scope, *, narrow=True):
        identity = record["id"]
        seasons = [
            {
                **season,
                "monitored": (
                    (not narrow and season["monitored"])
                    or season["seasonNumber"] in scope.seasons
                    or (
                        season["seasonNumber"] > 0
                        and (scope.all_regular or scope.future)
                    )
                ),
            }
            for season in record["seasons"]
        ]
        missing_seasons = scope.seasons - {s["seasonNumber"] for s in seasons}
        if missing_seasons:
            raise TerminalEngineError(
                "Requested season is missing from Sonarr metadata"
            )

        episodes = await self.api("/episode", params={"seriesId": identity})
        missing_episodes = scope.episodes - {
            (episode["seasonNumber"], episode["episodeNumber"]) for episode in episodes
        }
        if missing_episodes:
            raise TerminalEngineError(
                "Requested episode is missing from Sonarr metadata"
            )
        monitor_new = "all" if scope.all_regular or scope.future else "none"
        series_changes = {
            "monitored": scope.active,
            "seasons": seasons,
        }
        if "monitorNewItems" in record and (narrow or monitor_new == "all"):
            series_changes["monitorNewItems"] = monitor_new

        changes = []
        if any(record.get(field) != value for field, value in series_changes.items()):
            changes.append((f"/series/{identity}", {**record, **series_changes}))
        wanted = {True: [], False: []}
        for episode in episodes:
            selected = self.select_episode(scope, episode)
            if episode["monitored"] != selected and (narrow or selected):
                wanted[selected].append(episode["id"])
        for monitored, ids in wanted.items():
            if ids:
                changes.append(
                    ("/episode/monitor", {"episodeIds": ids, "monitored": monitored})
                )
        return changes
