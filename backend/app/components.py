import os
from urllib.parse import urlsplit
import httpx
from fastapi import HTTPException
from .config import current_settings

SERVICES = {
    "holyarrs": "媒体自动化引擎",
    "sonarr": "剧集引擎",
    "radarr": "电影引擎",
    "prowlarr": "资源索引",
    "qbittorrent": "下载器",
    "jellyfin": "媒体服务",
}


def setting(name, key, default=""):
    settings = current_settings.get()
    if settings is not None:
        return settings.service_connections.get(name, {}).get(key, default)
    return os.getenv(name.upper() + "_" + key.upper(), default)


def config(name):
    base = setting(name, "url").rstrip("/")
    if not base:
        raise HTTPException(503, SERVICES[name] + "尚未配置")
    if urlsplit(base).scheme not in ("http", "https") or not urlsplit(base).hostname:
        raise HTTPException(503, SERVICES[name] + "地址格式错误")
    return base


async def call(name, path, method="GET", payload=None, params=None):
    base = config(name)
    headers = {}
    key = setting(name, "api_key")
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
                        "username": setting("qbittorrent", "username", "admin"),
                        "password": setting("qbittorrent", "password"),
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
