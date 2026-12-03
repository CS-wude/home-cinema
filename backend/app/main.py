import asyncio
from typing import Optional, List
import os
import re
import secrets
import sqlite3
from weakref import WeakKeyDictionary
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit, quote, urlencode

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from .tracking import episode_status, select_queue, status

app = FastAPI(title="幕间 · 家庭影院", version="0.1.0")
DATA = Path(os.getenv("CINEMA_DATA", "./data"))
SERVICES = {
    "sonarr": "剧集引擎",
    "radarr": "电影引擎",
    "prowlarr": "资源索引",
    "qbittorrent": "下载器",
    "jellyfin": "媒体服务",
}
KINDS = {"tv", "movie"}
loop_locks = WeakKeyDictionary()


def db():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA / "cinema.sqlite", timeout=10)
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE IF NOT EXISTS requests (kind TEXT, external_id INTEGER, title TEXT, state TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind,external_id))"
    )
    con.commit()
    return con


def authorize(authorization: str = Header(default="")):
    token = os.getenv("CINEMA_TOKEN", "")
    if len(token) < 24:
        raise HTTPException(503, "请先设置至少 24 字符的 CINEMA_TOKEN")
    if not secrets.compare_digest(
        authorization.encode("utf-8"), ("Bearer " + token).encode("utf-8")
    ):
        raise HTTPException(401, "访问口令不正确")


def config(name):
    base = os.getenv(name.upper() + "_URL", "").rstrip("/")
    if not base:
        raise HTTPException(503, SERVICES[name] + "尚未配置")
    if urlsplit(base).scheme not in ("http", "https") or not urlsplit(base).hostname:
        raise HTTPException(503, SERVICES[name] + "地址格式错误")
    return base


async def call(name, path, method="GET", payload=None, params=None):
    base = config(name)
    headers = {}
    key = os.getenv(name.upper() + "_API_KEY", "")
    if name == "jellyfin":
        headers["X-Emby-Token"] = key
    elif name != "qbittorrent":
        headers["X-Api-Key"] = key
    try:
        async with httpx.AsyncClient(timeout=15, headers=headers) as client:
            if name == "qbittorrent":
                client.headers["Referer"] = base + "/"
                login = await client.post(
                    base + "/api/v2/auth/login",
                    data={
                        "username": os.getenv("QBITTORRENT_USERNAME", "admin"),
                        "password": os.getenv("QBITTORRENT_PASSWORD", ""),
                    },
                    headers={"Referer": base + "/"},
                )
                login.raise_for_status()
                if login.status_code != 204 and login.text.strip() != "Ok.":
                    raise HTTPException(502, "下载器登录失败")
            response = await client.request(
                method,
                base + path,
                json=payload if name != "qbittorrent" else None,
                data=payload if name == "qbittorrent" else None,
                params=params,
            )
            response.raise_for_status()
            if not response.content:
                return {}
            if (
                name == "qbittorrent"
                and "application/json" not in response.headers.get("content-type", "")
            ):
                return response.text
            return response.json()
    except httpx.TimeoutException:
        raise HTTPException(504, SERVICES[name] + "响应超时，请稍后重试")
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            502,
            SERVICES[name] + "返回错误（HTTP " + str(exc.response.status_code) + "）",
        )
    except (httpx.RequestError, ValueError):
        raise HTTPException(502, SERVICES[name] + "连接失败或返回格式不兼容")


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}


@app.get("/api/services", dependencies=[Depends(authorize)])
async def services():
    paths = {
        "sonarr": "/api/v3/system/status",
        "radarr": "/api/v3/system/status",
        "prowlarr": "/api/v1/system/status",
        "qbittorrent": "/api/v2/transfer/info",
        "jellyfin": "/System/Info",
    }

    async def check(name):
        if not os.getenv(name.upper() + "_URL"):
            return {
                "id": name,
                "name": SERVICES[name],
                "status": "unconfigured",
                "message": "尚未配置",
            }
        try:
            await call(name, paths[name])
            return {
                "id": name,
                "name": SERVICES[name],
                "status": "ready",
                "message": "连接正常",
            }
        except HTTPException as exc:
            return {
                "id": name,
                "name": SERVICES[name],
                "status": "error",
                "message": exc.detail,
            }

    return await asyncio.gather(*(check(name) for name in SERVICES))


@app.get("/api/search", dependencies=[Depends(authorize)])
async def search(
    q: str = Query(min_length=1, max_length=150),
    kind: str = Query(pattern="^(tv|movie)$"),
):
    name, entity = ("sonarr", "series") if kind == "tv" else ("radarr", "movie")
    items = await call(name, f"/api/v3/{entity}/lookup", params={"term": q})
    return [
        {
            "id": item.get("tvdbId" if kind == "tv" else "tmdbId"),
            "kind": kind,
            "title": item.get("title", ""),
            "year": item.get("year"),
            "overview": item.get("overview", ""),
            "existing": bool(item.get("id")),
        }
        for item in items
    ][:40]


@app.get("/api/resources", dependencies=[Depends(authorize)])
async def resources(q: str = Query(min_length=1, max_length=150)):
    items = await call(
        "prowlarr", "/api/v1/search", params={"query": q, "type": "search"}
    )
    # Never forward download URLs or site credentials to the browser.
    return [
        {
            "title": x.get("title"),
            "indexer": x.get("indexer"),
            "size": x.get("size"),
            "seeders": x.get("seeders"),
            "protocol": x.get("protocol"),
        }
        for x in items
    ][:100]


@app.get("/api/options/{kind}", dependencies=[Depends(authorize)])
async def options(kind: str):
    if kind not in KINDS:
        raise HTTPException(422, "类型无效")
    name = "sonarr" if kind == "tv" else "radarr"
    profiles, roots = await asyncio.gather(
        call(name, "/api/v3/qualityprofile"), call(name, "/api/v3/rootfolder")
    )
    return {
        "profiles": [{"id": x["id"], "name": x["name"]} for x in profiles],
        "roots": [{"path": x["path"], "freeSpace": x.get("freeSpace")} for x in roots],
    }


class Request(BaseModel):
    kind: str = Field(pattern="^(tv|movie)$")
    external_id: int = Field(gt=0)
    quality_profile_id: Optional[int] = Field(default=None, gt=0)
    root_folder: Optional[str] = Field(default=None, min_length=1, max_length=1024)
    search_now: bool = True
    seasons: Optional[List[int]] = Field(default=None, max_length=500)

    @field_validator("seasons")
    @classmethod
    def valid_seasons(cls, value):
        if value is not None and (
            not value or any(x < 0 for x in value) or len(value) != len(set(value))
        ):
            raise ValueError("请选择至少一季，季编号不得为负或重复")
        return value


@app.post("/api/requests", dependencies=[Depends(authorize)])
async def request_title(body: Request):
    if body.kind == "movie" and body.seasons is not None:
        raise HTTPException(422, "电影不支持季选择")
    name, entity, id_key = (
        ("sonarr", "series", "tvdbId")
        if body.kind == "tv"
        else ("radarr", "movie", "tmdbId")
    )
    locks = loop_locks.setdefault(
        asyncio.get_running_loop(), {kind: asyncio.Lock() for kind in KINDS}
    )
    async with locks[body.kind]:
        # Reconcile with the engine before writing, including after ambiguous timeouts.
        existing = await call(name, f"/api/v3/{entity}")
        match = next((x for x in existing if x.get(id_key) == body.external_id), None)
        if match:
            title, state = match["title"], "existing"
        else:
            if not body.quality_profile_id or not body.root_folder:
                raise HTTPException(422, "新增作品需要质量配置和媒体目录")
            choices = await options(body.kind)
            if body.quality_profile_id not in [
                x["id"] for x in choices["profiles"]
            ] or body.root_folder not in [x["path"] for x in choices["roots"]]:
                raise HTTPException(422, "请选择引擎已有的质量配置和媒体目录")
            prefix = "tvdb" if body.kind == "tv" else "tmdb"
            found = await call(
                name,
                f"/api/v3/{entity}/lookup",
                params={"term": f"{prefix}:{body.external_id}"},
            )
            match = next((x for x in found if x.get(id_key) == body.external_id), None)
            if not match:
                raise HTTPException(404, "作品未找到")
            payload = dict(match)
            payload.pop("id", None)
            payload.update(
                {
                    "qualityProfileId": body.quality_profile_id,
                    "rootFolderPath": body.root_folder,
                    "monitored": True,
                }
            )
            if body.kind == "tv":
                available = {x["seasonNumber"] for x in match.get("seasons", [])}
                if body.seasons is not None and not set(body.seasons).issubset(
                    available
                ):
                    raise HTTPException(422, "所选季不存在，请刷新作品详情")
                payload["monitorNewItems"] = "all" if body.seasons is None else "none"
                payload.update(
                    {
                        "seasonFolder": True,
                        "seriesType": match.get("seriesType", "standard"),
                        "seasons": [
                            {
                                **s,
                                "monitored": (
                                    s.get("seasonNumber") in body.seasons
                                    if body.seasons is not None
                                    else s.get("seasonNumber", 0) > 0
                                ),
                            }
                            for s in match.get("seasons", [])
                        ],
                        "addOptions": {
                            "monitor": "all",
                            "searchForMissingEpisodes": body.search_now,
                        },
                    }
                )
            else:
                payload.update(
                    {
                        "minimumAvailability": "released",
                        "addOptions": {"searchForMovie": body.search_now},
                    }
                )
            await call(name, f"/api/v3/{entity}", "POST", payload)
            title, state = match["title"], "monitoring"
        with closing(db()) as con:
            con.execute(
                "INSERT INTO requests(kind,external_id,title,state) VALUES(?,?,?,?) ON CONFLICT(kind,external_id) DO UPDATE SET state=excluded.state,updated=CURRENT_TIMESTAMP",
                (body.kind, body.external_id, title, state),
            )
            con.commit()
        return {
            "title": title,
            "state": state,
            "message": (
                "作品已在引擎中，请在引擎确认监控范围"
                if state == "existing"
                else "已交给引擎监控，实际下载取决于来源与质量规则"
            ),
        }


@app.get("/api/requests", dependencies=[Depends(authorize)])
def requests():
    with closing(db()) as con:
        return [
            dict(x) for x in con.execute("SELECT * FROM requests ORDER BY updated DESC")
        ]


@app.get("/api/downloads", dependencies=[Depends(authorize)])
async def downloads():
    items = await call("qbittorrent", "/api/v2/torrents/info")
    return [
        {
            k: x.get(k)
            for k in ("hash", "name", "progress", "state", "dlspeed", "eta", "size")
        }
        for x in items
    ]


@app.get("/api/library", dependencies=[Depends(authorize)])
async def library(q: str = Query(default="", max_length=150), page: int = 1):
    if not 1 <= page <= 10000:
        raise HTTPException(422, "页码超出范围")
    # Only query the configured family user's permitted library, never an admin-wide list.
    user = jellyfin_user()
    result = await call(
        "jellyfin",
        "/Users/" + user + "/Items",
        params={
            "Recursive": "true",
            "IncludeItemTypes": "Movie,Series",
            "SearchTerm": q,
            "StartIndex": (page - 1) * 60,
            "Fields": "ProviderIds",
            "Limit": 60,
            "SortBy": "DateCreated",
            "SortOrder": "Descending",
        },
    )
    return [media_item(x) for x in result.get("Items", [])]


async def engine_snapshot(kind):
    name, entity = ("sonarr", "series") if kind == "tv" else ("radarr", "movie")

    async def fetch_queue():
        records = []
        for page in range(1, 101):
            data = await call(
                name, "/api/v3/queue", params={"page": page, "pageSize": 100}
            )
            if not isinstance(data, dict) or not isinstance(data.get("records"), list):
                raise HTTPException(502, SERVICES[name] + "队列格式不兼容")
            total = data.get("totalRecords")
            if not isinstance(total, int) or total < 0:
                raise HTTPException(502, SERVICES[name] + "队列总数缺失或无效")
            records.extend(data["records"])
            if len(records) >= total:
                return records
            if not data["records"]:
                break
        raise HTTPException(502, SERVICES[name] + "队列不完整，请稍后刷新")

    entities, queue = await asyncio.gather(
        call(name, f"/api/v3/{entity}"),
        asyncio.wait_for(fetch_queue(), timeout=25),
        return_exceptions=True,
    )
    if isinstance(entities, Exception):
        return {
            "error": (
                entities.detail
                if isinstance(entities, HTTPException)
                else "引擎状态读取失败"
            )
        }
    queue_error = None
    if isinstance(queue, Exception):
        queue_error = (
            queue.detail if isinstance(queue, HTTPException) else "队列状态读取失败"
        )
        queue = []
    return {"entities": entities, "queue": queue, "queue_error": queue_error}


@app.get("/api/tracking", dependencies=[Depends(authorize)])
async def tracking():
    rows = requests()
    kinds = {x["kind"] for x in rows}
    snapshots = dict(
        zip(kinds, await asyncio.gather(*(engine_snapshot(k) for k in kinds)))
    )
    result = []
    for row in rows:
        snapshot = snapshots[row["kind"]]
        info = {**row, "file_count": None, "episode_count": None, "queue_count": 0}
        if snapshot.get("error"):
            info.update(status("unknown", snapshot["error"]))
        else:
            id_key, queue_key = (
                ("tvdbId", "seriesId") if row["kind"] == "tv" else ("tmdbId", "movieId")
            )
            match = next(
                (
                    x
                    for x in snapshot["entities"]
                    if x.get(id_key) == row["external_id"]
                ),
                None,
            )
            if match is None:
                info.update(status("removed", "该作品已不在引擎中，提交记录仍保留。"))
            else:
                queue = [
                    x for x in snapshot["queue"] if x.get(queue_key) == match["id"]
                ]
                info["queue_count"] = len(queue)
                if row["kind"] == "tv":
                    stats = match.get("statistics") or {}
                    info.update(
                        file_count=stats.get("episodeFileCount"),
                        episode_count=stats.get("episodeCount"),
                    )
                else:
                    info["file_count"] = int(bool(match.get("hasFile")))
                if queue:
                    info.update(select_queue(queue))
                elif snapshot["queue_error"]:
                    info.update(status("unknown", snapshot["queue_error"]))
                elif row["kind"] == "movie" and match.get("hasFile"):
                    info.update(
                        status("on_disk", "引擎已有文件；播放请到私人片库确认。")
                    )
                else:
                    info.update(
                        status(
                            "monitoring" if match.get("monitored") else "unmonitored"
                        )
                    )
        result.append(info)
    return result


@app.get("/api/tracking/tv/{external_id}/episodes", dependencies=[Depends(authorize)])
async def tracked_episodes(external_id: int):
    if external_id <= 0:
        raise HTTPException(422, "作品编号无效")
    with closing(db()) as con:
        row = con.execute(
            "SELECT 1 FROM requests WHERE kind='tv' AND external_id=?", (external_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "追剧记录不存在")
    snapshot = await engine_snapshot("tv")
    if snapshot.get("error"):
        raise HTTPException(502, snapshot["error"])
    match = next(
        (x for x in snapshot["entities"] if x.get("tvdbId") == external_id), None
    )
    if match is None:
        raise HTTPException(404, "作品已从剧集引擎移除")
    episodes = await call("sonarr", "/api/v3/episode", params={"seriesId": match["id"]})
    result = []
    for item in sorted(
        episodes, key=lambda x: (x.get("seasonNumber", 0), x.get("episodeNumber", 0))
    ):
        # Exact episode linkage only. Season packs without episodeId stay in the title queue.
        queue = [
            x
            for x in snapshot["queue"]
            if x.get("seriesId") == match["id"] and x.get("episodeId") == item.get("id")
        ]
        result.append(
            {
                "id": item["id"],
                "season": item.get("seasonNumber"),
                "number": item.get("episodeNumber"),
                "title": item.get("title", ""),
                "air_date": item.get("airDateUtc"),
                **episode_status(item, queue, snapshot["queue_error"]),
            }
        )
    return {
        "title": match["title"],
        "episodes": result,
        "queue_warning": snapshot["queue_error"],
    }


def kind_config(kind):
    if kind not in KINDS:
        raise HTTPException(422, "作品类型无效")
    return (
        ("sonarr", "series", "tvdbId", "tvdb")
        if kind == "tv"
        else ("radarr", "movie", "tmdbId", "tmdb")
    )


@app.get("/api/titles/{kind}/{external_id}", dependencies=[Depends(authorize)])
async def title_detail(kind: str, external_id: int):
    name, entity, id_key, prefix = kind_config(kind)
    if external_id <= 0:
        raise HTTPException(422, "作品编号无效")
    items = await call(
        name, f"/api/v3/{entity}/lookup", params={"term": f"{prefix}:{external_id}"}
    )
    match = next((x for x in items if x.get(id_key) == external_id), None)
    if match is None:
        raise HTTPException(404, "作品未找到")
    return {
        "id": external_id,
        "kind": kind,
        "title": match.get("title"),
        "year": match.get("year"),
        "overview": match.get("overview", ""),
        "genres": match.get("genres", []),
        "existing": bool(match.get("id")),
        "status": match.get("status"),
        "seasons": [
            {"number": x["seasonNumber"], "monitored": x.get("monitored", False)}
            for x in match.get("seasons", [])
        ],
    }


class DownloadAction(BaseModel):
    action: str = Field(pattern="^(pause|resume)$")


@app.post("/api/downloads/{torrent_hash}/control", dependencies=[Depends(authorize)])
async def control_download(torrent_hash: str, body: DownloadAction):
    if not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", torrent_hash):
        raise HTTPException(422, "下载任务编号无效")
    current = await call(
        "qbittorrent", "/api/v2/torrents/info", params={"hashes": torrent_hash}
    )
    if not current:
        raise HTTPException(404, "下载任务不存在")
    version = await call("qbittorrent", "/api/v2/app/version")
    match = re.match(r"v?(\d+)\.", str(version))
    if not match:
        raise HTTPException(502, "下载器版本无法识别")
    method = (
        {"pause": "stop", "resume": "start"}
        if int(match.group(1)) >= 5
        else {"pause": "pause", "resume": "resume"}
    )[body.action]
    await call(
        "qbittorrent", f"/api/v2/torrents/{method}", "POST", {"hashes": torrent_hash}
    )
    return {"message": "暂停指令已提交" if body.action == "pause" else "继续指令已提交"}


def jellyfin_user():
    user = os.getenv("JELLYFIN_USER_ID", "")
    if not re.fullmatch(r"[a-fA-F0-9-]{1,64}", user):
        raise HTTPException(503, "请配置有效的 JELLYFIN_USER_ID")
    return user


def public_play_url(item_id):
    public = os.getenv("JELLYFIN_PUBLIC_URL", "").rstrip("/")
    parsed = urlsplit(public)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        return None
    return public + "/web/#/details?" + urlencode({"id": item_id})


def media_item(item):
    data = item.get("UserData") or {}
    ticks = item.get("RunTimeTicks") or 0
    position = data.get("PlaybackPositionTicks") or 0
    return {
        "id": item["Id"],
        "title": item["Name"],
        "year": item.get("ProductionYear"),
        "kind": item.get("Type"),
        "url": public_play_url(item["Id"]),
        "played": bool(data.get("Played")),
        "progress": min(1, max(0, position / ticks)) if ticks else 0,
        "season": item.get("ParentIndexNumber"),
        "number": item.get("IndexNumber"),
        "series_title": item.get("SeriesName"),
        "provider_ids": {
            k: str(v)
            for k, v in (item.get("ProviderIds") or {}).items()
            if k in ("Tmdb", "Tvdb", "Imdb")
        },
    }


@app.get("/api/home", dependencies=[Depends(authorize)])
async def home():
    user = jellyfin_user()

    async def fetch(path, params):
        try:
            data = await call("jellyfin", path, params=params)
            values = data if isinstance(data, list) else data.get("Items", [])
            return {"items": [media_item(x) for x in values], "error": None}
        except HTTPException as exc:
            return {"items": [], "error": exc.detail}

    resume, latest = await asyncio.gather(
        fetch(f"/Users/{user}/Items/Resume", {"Limit": 12, "MediaTypes": "Video"}),
        fetch(
            f"/Users/{user}/Items/Latest",
            {"Limit": 12, "IncludeItemTypes": "Movie,Episode"},
        ),
    )
    return {"resume": resume, "latest": latest}


@app.get("/api/library/{item_id}/episodes", dependencies=[Depends(authorize)])
async def library_episodes(item_id: str):
    if not re.fullmatch(r"[a-fA-F0-9-]{1,64}", item_id):
        raise HTTPException(422, "媒体编号无效")
    user = jellyfin_user()
    # The user-scoped item check precedes the series endpoint.
    item = await call("jellyfin", f"/Users/{user}/Items/{item_id}")
    if item.get("Type") != "Series":
        raise HTTPException(422, "该条目不是剧集")
    data = await call("jellyfin", f"/Shows/{item_id}/Episodes", params={"userId": user})
    return [media_item(x) for x in data.get("Items", [])]


@app.get("/api/discover", dependencies=[Depends(authorize)])
async def discover(
    q: str = Query(min_length=1, max_length=150),
    kind: str = Query(pattern="^(tv|movie)$"),
):
    async def group(fn):
        try:
            return {"items": await fn(), "error": None}
        except HTTPException as exc:
            return {"items": [], "error": exc.detail}

    titles, local = await asyncio.gather(
        group(lambda: search(q, kind)), group(lambda: library(q))
    )
    seen = set()
    titles["items"] = [
        x
        for x in titles["items"]
        if x["id"] and not (x["id"] in seen or seen.add(x["id"]))
    ]
    return {"titles": titles, "local": local}


@app.get("/api/readiness", dependencies=[Depends(authorize)])
async def readiness():
    async def engine_checks(kind):
        try:
            name = "sonarr" if kind == "tv" else "radarr"
            choices, clients, indexers = await asyncio.gather(
                options(kind),
                call(name, "/api/v3/downloadclient"),
                call(name, "/api/v3/indexer"),
            )
            return {
                "id": kind,
                "label": "剧集链路" if kind == "tv" else "电影链路",
                "checks": [
                    {"label": "质量规则", "ready": bool(choices["profiles"])},
                    {"label": "媒体目录", "ready": bool(choices["roots"])},
                    {
                        "label": "已启用下载器",
                        "ready": any(x.get("enable") for x in clients),
                    },
                    {
                        "label": "已启用索引来源",
                        "ready": any(
                            x.get("enableRss") or x.get("enableAutomaticSearch")
                            for x in indexers
                        ),
                    },
                ],
                "error": None,
            }
        except HTTPException as exc:
            return {
                "id": kind,
                "label": "剧集链路" if kind == "tv" else "电影链路",
                "checks": [],
                "error": exc.detail,
            }

    return {
        "engines": await asyncio.gather(engine_checks("tv"), engine_checks("movie")),
        "play_url_configured": bool(public_play_url("test")),
        "note": "仅检查配置是否存在，不代表资源可用、磁盘可写或播放已验收。",
    }


dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True), name="web")
