"""Hash-directed magnet submission via the qBittorrent 4/5 Web API."""

import base64
import re
from urllib.parse import parse_qs, urlsplit

from .base import EngineClient, UnsupportedEngineOperation


class QBittorrent(EngineClient):
    name = "qbittorrent"
    prefix = "/api/v2"

    @staticmethod
    def infohash(magnet: str) -> str:
        parsed = urlsplit(magnet)
        if parsed.scheme != "magnet" or parsed.netloc or parsed.path or parsed.fragment:
            raise UnsupportedEngineOperation(
                "qBittorrent requires a v1 magnet info hash"
            )
        hashes = parse_qs(parsed.query).get("xt", [])
        if len(hashes) == 1 and hashes[0].lower().startswith("urn:btih:"):
            digest = hashes[0][9:]
            if re.fullmatch(r"[0-9a-fA-F]{40}", digest):
                return digest.lower()
            if re.fullmatch(r"[a-zA-Z2-7]{32}", digest):
                return base64.b32decode(digest, casefold=True).hex()
        raise UnsupportedEngineOperation(
            "qBittorrent requires exactly one v1 magnet info hash"
        )

    async def reconcile(self, digest: str) -> bool:
        rows = await self.request(
            self.prefix + "/torrents/info", params={"hashes": digest}
        )
        if not isinstance(rows, list):
            raise ConnectionError("Unexpected torrent list response")
        return any(row.get("hash", "").lower() == digest for row in rows)

    async def add(self, magnet: str, *, stopped: bool = False) -> str:
        if any(character.isspace() for character in magnet):
            raise UnsupportedEngineOperation("Only one magnet may be submitted")
        digest = self.infohash(magnet)
        version = await self.request(self.prefix + "/app/version")
        match = re.fullmatch(
            r"v?([45])\.[0-9]+\.[0-9]+(?:[-+].*)?", str(version).strip()
        )
        if not match:
            raise UnsupportedEngineOperation("Unsupported qBittorrent release")
        if await self.reconcile(digest):
            return digest
        state_flag = "paused" if match[1] == "4" else "stopped"
        await self.request(
            self.prefix + "/torrents/add",
            "POST",
            {"urls": magnet, state_flag: str(stopped).lower()},
        )
        if not await self.reconcile(digest):
            raise ConnectionError("Torrent add result is unconfirmed")
        return digest
