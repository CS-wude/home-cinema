"""Isolated UI fixture. Never connects to media services or writes production data.
Run from repository root: .venv/bin/python -m backend.tests.ui_fixture
"""

import os
import tempfile
from pathlib import Path

import uvicorn

from backend.app.routers import legacy as main

added = []
paused = False


async def upstream(name, path, *args, **kwargs):
    global paused
    if path.endswith("/lookup"):
        return [
            {
                "tvdbId": 22,
                "title": "选择季测试作品",
                "year": 2020,
                "overview": "测试环境中的作品简介，不是真实媒体来源。",
                "genres": ["测试"],
                "seasons": [{"seasonNumber": i} for i in range(3)],
            }
        ]
    if path.endswith("/downloadclient"):
        return [{"enable": True}]
    if path.endswith("/indexer"):
        return [{"enableRss": True, "enableAutomaticSearch": True}]
    if path.endswith("/qualityprofile"):
        return [{"id": 1, "name": "1080p 测试规则"}]
    if path.endswith("/rootfolder"):
        return [{"path": "/data/media/tv", "freeSpace": 100000000000}]
    if path == "/api/v2/app/version":
        return "v5.3.1"
    if path == "/api/v2/torrents/stop":
        paused = True
        return {}
    if path == "/api/v2/torrents/start":
        paused = False
        return {}
    if path == "/api/v2/torrents/info":
        return [
            {
                "hash": "a" * 40,
                "name": "测试下载任务",
                "progress": 0.75,
                "state": "stoppedDL" if paused else "downloading",
                "dlspeed": 0 if paused else 1048576,
            }
        ]
    if path == "/api/v1/search":
        return [
            {"title": "测试资源", "size": 1024, "indexer": "隔离测试来源", "seeders": 3}
        ]
    if name == "jellyfin":
        media = {
            "Id": "def456",
            "Name": "本地测试剧集",
            "Type": "Series",
            "ProductionYear": 2020,
        }
        episode = {
            "Id": "fed321",
            "Name": "测试第一集",
            "Type": "Episode",
            "RunTimeTicks": 100,
            "UserData": {"PlaybackPositionTicks": 25},
            "ParentIndexNumber": 1,
            "IndexNumber": 1,
        }
        if path.endswith("/Items/def456"):
            return media
        if path.endswith("/Episodes"):
            return {"Items": [episode]}
        if path.endswith("/Resume") or path.endswith("/Latest"):
            return {"Items": [episode]}
        return {"Items": [media]}
    if path.endswith("/series") and args and args[0] == "POST":
        added.append({**args[1], "id": 2})
        return added[-1]
    if path.endswith("/system/status") or path in (
        "/System/Info",
        "/api/v2/transfer/info",
    ):
        return {"version": "test-fixture"}
    if path.endswith("/series"):
        return [
            {
                "id": 1,
                "tvdbId": 12,
                "title": "测试剧集 · UI fixture",
                "monitored": True,
                "statistics": {"episodeFileCount": 1, "episodeCount": 4},
            }
        ] + added
    if path.endswith("/queue"):
        return {
            "totalRecords": 2,
            "records": [
                {
                    "seriesId": 1,
                    "episodeId": 2,
                    "status": "downloading",
                    "size": 100,
                    "sizeleft": 25,
                },
                {
                    "seriesId": 1,
                    "episodeId": 3,
                    "trackedDownloadState": "importBlocked",
                },
            ],
        }
    if path.endswith("/episode"):
        return [
            {
                "id": 1,
                "seasonNumber": 1,
                "episodeNumber": 1,
                "title": "已有文件",
                "hasFile": True,
            },
            {
                "id": 2,
                "seasonNumber": 1,
                "episodeNumber": 2,
                "title": "下载途中",
                "monitored": True,
            },
            {
                "id": 3,
                "seasonNumber": 1,
                "episodeNumber": 3,
                "title": "导入受阻",
                "monitored": True,
            },
            {
                "id": 4,
                "seasonNumber": 1,
                "episodeNumber": 4,
                "title": "未来更新",
                "monitored": True,
                "airDateUtc": "2099-01-01T00:00:00Z",
            },
        ]
    raise RuntimeError("Unexpected test fixture path")


if __name__ == "__main__":
    os.environ["CINEMA_TOKEN"] = "ui-test-only-token-not-a-real-secret"
    os.environ["JELLYFIN_USER_ID"] = "abc123"
    os.environ["JELLYFIN_PUBLIC_URL"] = "http://127.0.0.1:8263/test-player"
    with tempfile.TemporaryDirectory(prefix="cinema-ui-test-") as directory:
        main.DATA = Path(directory)
        main.call = upstream
        with main.db() as con:
            con.execute(
                "INSERT INTO requests(kind,external_id,title,state) VALUES('tv',12,'测试剧集 · UI fixture','monitoring')"
            )
        from backend.app.main import create_app

        uvicorn.run(create_app(), host="127.0.0.1", port=8263)
