"""Isolated full-product fixture: generated media, real application code, no network."""

import copy, json, re, subprocess, tempfile, threading, time
from pathlib import Path
import httpx
from backend.app.config import Settings, current_settings
from backend.app.auth import AuthStore
from backend.app.personal import PersonalStore
from backend.app.engines.handler import SyncSubscriptionHandler
from backend.app.offline import OfflineStore, OfflineHandler
from backend.app.transfers import TransferHandler
from backend.app.worker import Worker

MOVIE = "a" * 32
SERIES = "c" * 32
EPISODE = "d" * 32
USER = "b" * 32
PASSWORD = "fixture-passphrase-2026"


def generate_media(path):
    import imageio_ffmpeg

    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100",
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-af",
            "volume=0",
            "-movflags",
            "+faststart",
            str(path),
        ],
        check=True,
    )


class FixtureBytes(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data

    def __iter__(self):
        yield self.data

    async def __aiter__(self):
        yield self.data


class ProductFixture:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.media = self.directory / "sample.mp4"
        generate_media(self.media)
        connections = {
            name: {
                "url": "https://" + name + ".fixture",
                "api_key": "fixture-only",
                "quality_profile_id": "1",
                "root_folder_path": "/fixture/media",
            }
            for name in ("sonarr", "radarr", "jellyfin", "qbittorrent", "sabnzbd")
        }
        self.settings = Settings(
            self.directory / "cinema.sqlite",
            "fixture-only-bootstrap-token-2026",
            connections,
        )
        self.store = PersonalStore(self.settings.database_path)
        auth = AuthStore(self.store.path)
        self.owner = auth.bootstrap("fixture-owner", PASSWORD)
        self.member = auth.create_member(
            self.owner, "fixture-member", PASSWORD, "member", jellyfin_user_id="f" * 32
        )
        self.child = auth.create_member(
            self.owner, "fixture-child", PASSWORD, "child", jellyfin_user_id="e" * 32
        )
        with self.store.transaction() as con:
            con.execute(
                "UPDATE members SET jellyfin_user_id=? WHERE id=?",
                (USER, self.owner.user_id),
            )
        self.series = []
        self.movies = []
        self.tags = []
        self.commands = []
        self.episodes = [
            {
                "id": 1,
                "seriesId": 1,
                "seasonNumber": 1,
                "episodeNumber": 1,
                "title": "测试第一集",
                "airDateUtc": "2020-01-01T00:00:00Z",
                "hasFile": False,
                "monitored": False,
            },
            {
                "id": 2,
                "seriesId": 1,
                "seasonNumber": 2,
                "episodeNumber": 1,
                "title": "测试第二季",
                "airDateUtc": "2020-01-01T00:00:00Z",
                "hasFile": False,
                "monitored": False,
            },
        ]
        self.movie = {
            "Id": MOVIE,
            "Name": "测试影片 · 合成画面",
            "Type": "Movie",
            "RunTimeTicks": 120000000,
            "OfficialRating": "PG",
            "ProviderIds": {"Tmdb": "12"},
            "ProductionYear": 2026,
            "Path": str(self.media),
        }
        self.show = {
            "Id": SERIES,
            "Name": "测试剧集",
            "Type": "Series",
            "OfficialRating": "PG",
            "ProviderIds": {"Tvdb": "22"},
        }
        self.episode = {
            "Id": EPISODE,
            "Name": "测试第一集",
            "Type": "Episode",
            "SeriesId": SERIES,
            "SeriesName": "测试剧集",
            "ParentIndexNumber": 1,
            "IndexNumber": 1,
            "OfficialRating": "PG",
            "RunTimeTicks": 120000000,
        }
        self.stop = threading.Event()

    async def call(self, name, path, method="GET", payload=None, params=None):
        params = params or {}
        payload = payload or {}
        if name == "jellyfin":
            if re.fullmatch("/Users/[a-f0-9]{32}", path):
                return {
                    "Id": path.split("/")[-1],
                    "Policy": {"IsDisabled": False, "EnableMediaPlayback": True},
                }
            if path.endswith("/PlaybackInfo"):
                return {
                    "MediaSources": [
                        {
                            "Id": "source1",
                            "Name": "合成测试版本",
                            "Protocol": "File",
                            "SupportsDirectPlay": True,
                            "RunTimeTicks": 120000000,
                            "MediaStreams": [
                                {
                                    "Index": 0,
                                    "Type": "Audio",
                                    "Language": "eng",
                                    "Codec": "aac",
                                }
                            ],
                        }
                    ]
                }
            if path.startswith("/Items/"):
                return copy.deepcopy(
                    {MOVIE: self.movie, SERIES: self.show, EPISODE: self.episode}.get(
                        path.split("/")[2], {}
                    )
                )
            if path.endswith("/Episodes"):
                return {"Items": [copy.deepcopy(self.episode)]}
            if path.endswith("/Resume"):
                return {"Items": []}
            if path.endswith("/Latest"):
                return [copy.deepcopy(self.movie)]
            if "/Items" in path:
                return {"Items": [copy.deepcopy(self.movie), copy.deepcopy(self.show)]}
        if name == "qbittorrent":
            if path.endswith("/app/version"):
                return "v5.3.1"
            if path.endswith("/torrents/info"):
                return []
        if name == "prowlarr" and "/system/" in path:
            return {"version": "fixture-only"}
        if name in ("sonarr", "radarr"):
            entity = "series" if name == "sonarr" else "movie"
            records = self.series if name == "sonarr" else self.movies
            if path.endswith("/lookup"):
                if name == "sonarr":
                    return [
                        {
                            "tvdbId": 22,
                            "title": "测试剧集",
                            "year": 2026,
                            "certification": "PG",
                            "overview": "隔离测试数据，非真实来源",
                            "seasons": [
                                {"seasonNumber": 1, "monitored": False},
                                {"seasonNumber": 2, "monitored": False},
                            ],
                            "seriesType": "standard",
                        }
                    ]
                return [
                    {
                        "tmdbId": 12,
                        "title": "测试影片",
                        "year": 2026,
                        "certification": "PG",
                        "overview": "合成测试媒体",
                    }
                ]
            if path.endswith("/qualityprofile"):
                return [{"id": 1, "name": "测试1080p"}]
            if path.endswith("/rootfolder"):
                return [{"path": "/fixture/media", "freeSpace": 100000000000}]
            if path.endswith("/tag"):
                if method == "POST":
                    self.tags.append({"id": len(self.tags) + 1, **payload})
                    return self.tags[-1]
                return copy.deepcopy(self.tags)
            if path == f"/api/v3/{entity}":
                if method == "POST":
                    records.append({"id": len(records) + 1, **payload})
                    return copy.deepcopy(records[-1])
                return copy.deepcopy(records)
            if path.startswith(f"/api/v3/{entity}/") and method == "PUT":
                id = int(path.rsplit("/", 1)[-1])
                records[:] = [
                    copy.deepcopy(payload) if x["id"] == id else x for x in records
                ]
                return payload
            if path == "/api/v3/episode":
                return copy.deepcopy(self.episodes)
            if path == "/api/v3/episode/monitor":
                for ep in self.episodes:
                    if ep["id"] in payload["episodeIds"]:
                        ep["monitored"] = payload["monitored"]
                return {}
            if path == "/api/v3/queue":
                return {"records": [], "totalRecords": 0}
            if path == "/api/v3/calendar":
                return [
                    {
                        "series": {"tvdbId": 22, "title": "测试剧集"},
                        "seasonNumber": 1,
                        "episodeNumber": 1,
                        "title": "测试新集",
                        "airDateUtc": "2026-12-04T12:00:00Z",
                        "hasFile": False,
                    }
                ]
            if path == "/api/v3/command":
                if method == "POST":
                    self.commands.append(
                        {
                            "id": len(self.commands) + 1,
                            "body": copy.deepcopy(payload),
                            "name": payload["name"],
                            "status": "completed",
                            "startedOn": "2026-12-01T00:00:00Z",
                        }
                    )
                    return self.commands[-1]
                return copy.deepcopy(self.commands)
            if path.startswith("/api/v3/command/"):
                return copy.deepcopy(self.commands[int(path.rsplit("/", 1)[-1]) - 1])
            if path.endswith("/downloadclient") or path.endswith("/indexer"):
                return [
                    {"enable": True, "enableRss": True, "enableAutomaticSearch": True}
                ]
            if "/system/" in path:
                return {"version": "fixture-only"}
        raise RuntimeError(
            "Unimplemented isolated fixture request: " + name + " " + path
        )

    def media_response(self, request):
        if "/Images/Primary" in request.url.path:
            import base64

            return httpx.Response(
                200,
                headers={"Content-Type": "image/png"},
                stream=FixtureBytes(
                    base64.b64decode(
                        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jNoAAAAAASUVORK5CYII="
                    )
                ),
            )
        if "/Videos/" not in request.url.path:
            return httpx.Response(404)
        data = self.media.read_bytes()
        headers = {
            "Content-Type": "video/mp4",
            "Accept-Ranges": "bytes",
            "ETag": '"fixture-v1"',
        }
        status = 200
        if value := request.headers.get("range"):
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", value)
            if not match:
                return httpx.Response(416)
            start = int(match[1])
            end = min(int(match[2]), len(data) - 1) if match[2] else len(data) - 1
            if start >= len(data) or end < start:
                return httpx.Response(
                    416, headers={"Content-Range": f"bytes */{len(data)}"}
                )
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            data = data[start : end + 1]
            status = 206
        headers["Content-Length"] = str(len(data))
        return httpx.Response(status, headers=headers, stream=FixtureBytes(data))

    def install(self, monkeypatch):
        from backend.app import components
        from backend.app.routers import legacy, playback as proxy, images

        monkeypatch.setattr(components, "call", self.call)
        monkeypatch.setattr(legacy, "call", self.call)
        monkeypatch.setattr(
            images,
            "image_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(self.media_response),
                follow_redirects=False,
            ),
        )
        monkeypatch.setattr(
            proxy,
            "stream_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(self.media_response),
                follow_redirects=False,
            ),
        )

    def worker(self):
        return Worker(
            self.store,
            {
                "sync_subscription": SyncSubscriptionHandler(self.store),
                "offline_prepare": OfflineHandler(
                    OfflineStore(self.store.path),
                    client_factory=lambda **kw: httpx.Client(
                        transport=httpx.MockTransport(self.media_response), **kw
                    ),
                ),
                "source_transfer": TransferHandler(
                    self.settings, transport=httpx.MockTransport(self.media_response)
                ),
            },
        )

    def drain(self):
        token = current_settings.set(self.settings)
        try:
            worker = self.worker()
            for _ in range(20):
                if not worker.run_once():
                    break
        finally:
            current_settings.reset(token)

    def background(self):
        def loop():
            from backend.app.reconcile import reconcile_all
            import asyncio

            while not self.stop.wait(1):
                self.drain()
                token = current_settings.set(self.settings)
                try:
                    asyncio.run(reconcile_all(self.store))
                finally:
                    current_settings.reset(token)

        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        return thread


def main():
    import uvicorn
    from pytest import MonkeyPatch
    from backend.app.main import create_app

    with (
        tempfile.TemporaryDirectory(prefix="cinema-product-fixture-") as directory,
        MonkeyPatch.context() as patch,
    ):
        fixture = ProductFixture(directory)
        fixture.install(patch)
        thread = fixture.background()
        try:
            uvicorn.run(
                create_app(fixture.settings),
                host="127.0.0.1",
                port=8264,
                log_level="warning",
            )
        finally:
            fixture.stop.set()
            thread.join(timeout=2)


if __name__ == "__main__":
    main()
