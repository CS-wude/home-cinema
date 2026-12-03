"""Radarr v3 movie monitoring."""

from .arr import Arr
from .base import TerminalEngineError, UnsupportedEngineOperation


class Radarr(Arr):
    name, kind, entity = "radarr", "movie", "movie"
    provider, identity = "tmdb", "tmdbId"

    async def capabilities(self):
        return {"all_regular", "unmonitor"}

    def validate(self, key, scope):
        super().validate(key, scope)
        if scope.future or scope.seasons or scope.episodes:
            raise UnsupportedEngineOperation(
                "Movie subscriptions require the whole movie"
            )

    async def lookup(self, key):
        item = await self.api("/movie/lookup/tmdb", params={"tmdbId": key.external_id})
        if item.get("tmdbId") != key.external_id:
            raise TerminalEngineError("Movie lookup identity does not match")
        return item

    @staticmethod
    def create_options(scope):
        return {"monitored": scope.active, "addOptions": {"searchForMovie": False}}

    async def search_payload(self, record, scope, approved):
        if scope.active and approved.active and record.get("hasFile") is False:
            return {"name": "MoviesSearch", "movieIds": [record["id"]]}
        return None

    async def changes(self, record, scope, *, narrow=True):
        if record["monitored"] == scope.active:
            return []
        return [(f'/movie/{record["id"]}', {**record, "monitored": scope.active})]
