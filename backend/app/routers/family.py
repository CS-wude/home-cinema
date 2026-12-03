"""Member-scoped application surface, separate from legacy global administration."""

import asyncio
import json
import re
from contextlib import closing
from dataclasses import replace
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from ..contracts import FamilyRequestRecord, SubscriptionRecord, NotificationRecord
from ..auth import Principal, authorize_media
from ..config import current_settings, Settings
from ..db import connect
from ..subscriptions import FamilyStore, media_key
from .auth import resolve_request, store as auth_store
from . import legacy

router = APIRouter(prefix="/api/v1/family", tags=["family"])


def repo():
    return FamilyStore(auth_store().path)


def rating(details):
    certificate = str(details.get("certification", "")).upper().replace(" ", "")
    return {
        "G": 0,
        "TV-Y": 0,
        "TV-Y7": 7,
        "TV-G": 0,
        "PG": 8,
        "TV-PG": 10,
        "PG-13": 13,
        "TV-14": 14,
        "R": 17,
        "NC-17": 18,
        "TV-MA": 18,
        "U": 0,
        "12": 12,
        "12A": 12,
        "15": 15,
        "18": 18,
    }.get(certificate)


def key_for(kind, external_id):
    key = {
        "kind": kind,
        "provider": "tvdb" if kind == "tv" else "tmdb",
        "external_id": str(external_id),
    }
    try:
        media_key(key)
    except ValueError:
        raise HTTPException(422, "作品编号无效")
    return key


async def lookup(kind, external_id):
    name, entity, id_key, prefix = legacy.kind_config(kind)
    items = await legacy.call(
        name, f"/api/v3/{entity}/lookup", params={"term": f"{prefix}:{external_id}"}
    )
    match = next((x for x in items if str(x.get(id_key)) == str(external_id)), None)
    if match is None:
        raise HTTPException(404, "作品未找到")
    return match


def visible(actor, details):
    try:
        authorize_media(actor, rating=rating(details))
    except PermissionError:
        raise HTTPException(403, "此内容不在成员可访问范围")


def title_dto(kind, item):
    return {
        "id": item.get("tvdbId" if kind == "tv" else "tmdbId"),
        "kind": kind,
        "title": item.get("title", ""),
        "overview": item.get("overview", ""),
        "year": item.get("year"),
        "existing": bool(item.get("id")),
        "certification": item.get("certification"),
        "genres": item.get("genres", []),
        "seasons": [
            {"number": s["seasonNumber"], "monitored": s.get("monitored", False)}
            for s in item.get("seasons", [])
        ],
    }


@router.get("/search")
async def search(
    q: str = Query(min_length=1, max_length=150),
    kind: str = Query(pattern="^(tv|movie)$"),
    actor: Principal = Depends(resolve_request),
):
    name, entity, id_key, _ = legacy.kind_config(kind)
    items = await legacy.call(name, f"/api/v3/{entity}/lookup", params={"term": q})
    result = []
    seen = set()
    for item in items:
        if not item.get(id_key) or item[id_key] in seen:
            continue
        try:
            visible(actor, item)
        except HTTPException:
            continue
        repo().cache_media(key_for(kind, item[id_key]), item, rating=rating(item))
        result.append(title_dto(kind, item))
        seen.add(item[id_key])
    return result[:100]


@router.get("/titles/{kind}/{external_id}")
async def detail(
    kind: str, external_id: int, actor: Principal = Depends(resolve_request)
):
    key = key_for(kind, external_id)
    item = await lookup(kind, external_id)
    visible(actor, item)
    repo().cache_media(key, item, rating=rating(item))
    return title_dto(kind, item)


async def verify_policy(policy):
    from ..rules import profile_available

    try:
        if not await profile_available(policy):
            raise HTTPException(409, "当前引擎无法提供所选质量配置")
    except ConnectionError:
        raise HTTPException(502, "质量配置验证失败")


class NewRequest(BaseModel):
    policy_id: str | None = None
    media_key: dict
    scope: dict


class Revision(BaseModel):
    revision: int = Field(ge=1, strict=True)


def render(rows, actor):
    with closing(connect(auth_store().path)) as con:
        result = []
        for row in rows:
            media = con.execute(
                "SELECT details,rating FROM media_catalog WHERE media_key=?",
                (row["media_key"],),
            ).fetchone()
            try:
                authorize_media(actor, rating=media["rating"] if media else None)
            except PermissionError:
                continue
            result.append(
                {
                    **row,
                    "media_key": json.loads(row["media_key"]),
                    "scope": json.loads(row["scope"]),
                    "policy_snapshot": (
                        json.loads(row["policy_snapshot"])
                        if row.get("policy_snapshot")
                        else None
                    ),
                    "title": (
                        json.loads(media["details"]).get("title", "") if media else ""
                    ),
                }
            )
        return result


@router.post("/requests", response_model=FamilyRequestRecord)
async def request_media(body: NewRequest, actor: Principal = Depends(resolve_request)):
    try:
        encoded = media_key(body.media_key)
        key = json.loads(encoded)
        item = await lookup(key["kind"], key["external_id"])
        visible(actor, item)
        repo().cache_media(key, item, rating=rating(item))
        verified_revision = None
        if actor.role == "admin" and body.policy_id:
            from ..rules import active_policy

            with repo().transaction() as con:
                policy = active_policy(con, body.policy_id, key["kind"])
            await verify_policy(policy)
            verified_revision = policy["revision"]
        return render(
            [
                repo().request_media(
                    actor, key, body.scope, body.policy_id, verified_revision
                )
            ],
            actor,
        )[0]
    except PermissionError:
        raise HTTPException(403, "请求超出成员权限")
    except (ValueError, TypeError, KeyError):
        raise HTTPException(422, "请求范围、身份或配额无效")


@router.get("/requests", response_model=list[FamilyRequestRecord])
def requests(actor: Principal = Depends(resolve_request)):
    return render(repo().requests_for(actor), actor)


@router.get("/approvals", response_model=list[FamilyRequestRecord])
def approvals(actor: Principal = Depends(resolve_request)):
    try:
        return render(repo().requests_for(actor, pending=True), actor)
    except PermissionError:
        raise HTTPException(403, "需要管理员权限")


@router.post("/requests/{request_id}/approve")
async def approve(
    request_id: str, body: Revision, actor: Principal = Depends(resolve_request)
):
    try:
        if actor.role != "admin":
            raise PermissionError()
        with repo().transaction() as con:
            row = con.execute(
                "SELECT status, policy_snapshot FROM media_requests WHERE id=?",
                (request_id,),
            ).fetchone()
        if row and row["status"] == "pending" and row["policy_snapshot"]:
            await verify_policy(json.loads(row["policy_snapshot"]))
        task = repo().approve_request(actor, request_id, body.revision)
        return {"id": task["id"], "state": task["state"]}
    except PermissionError:
        raise HTTPException(403, "需要管理员权限")
    except ValueError:
        raise HTTPException(409, "请求状态已变化，请刷新")


@router.post("/requests/{request_id}/reject")
def reject(
    request_id: str, body: Revision, actor: Principal = Depends(resolve_request)
):
    try:
        repo().reject_request(actor, request_id, body.revision)
        return {"message": "已拒绝请求"}
    except PermissionError:
        raise HTTPException(403, "需要管理员权限")
    except ValueError:
        raise HTTPException(409, "请求状态已变化，请刷新")


@router.get("/subscriptions", response_model=list[SubscriptionRecord])
def subscriptions(actor: Principal = Depends(resolve_request)):
    return render(repo().subscriptions(actor), actor)


@router.delete("/subscriptions/{subscription_id}")
def unsubscribe(
    subscription_id: str,
    revision: int = Query(ge=1),
    actor: Principal = Depends(resolve_request),
):
    try:
        repo().unsubscribe(actor, subscription_id, revision)
        return {"message": "已取消个人订阅；其他成员订阅和共享文件保留"}
    except PermissionError:
        raise HTTPException(403, "不能修改其他成员订阅")
    except ValueError:
        raise HTTPException(409, "订阅状态已变化，请刷新")


async def personal_media(actor, fn):
    if not actor.jellyfin_user_id:
        raise HTTPException(503, "管理员尚未绑定此成员的媒体账号")
    settings = current_settings.get() or Settings.from_env()
    connections = {
        **settings.service_connections,
        "jellyfin": {
            **settings.service_connections.get("jellyfin", {}),
            "user_id": actor.jellyfin_user_id,
        },
    }
    token = current_settings.set(replace(settings, service_connections=connections))
    try:
        return await fn()
    finally:
        current_settings.reset(token)


def media_visible(actor, item, inherited=None):
    certificate = item.get("OfficialRating") or item.get("CustomRating") or inherited
    try:
        authorize_media(actor, rating=rating({"certification": certificate}))
    except PermissionError:
        return False
    return True


def user_id(actor):
    if not actor.jellyfin_user_id or not re.fullmatch(
        r"[a-fA-F0-9-]{1,64}", actor.jellyfin_user_id
    ):
        raise HTTPException(503, "管理员尚未绑定有效的成员媒体账号")
    return actor.jellyfin_user_id


@router.get("/library")
async def library(
    q: str = Query(default="", max_length=150),
    page: int = Query(default=1, ge=1, le=10000),
    actor: Principal = Depends(resolve_request),
):
    result = await legacy.call(
        "jellyfin",
        f"/Users/{user_id(actor)}/Items",
        params={
            "Recursive": "true",
            "IncludeItemTypes": "Movie,Series",
            "SearchTerm": q,
            "StartIndex": (page - 1) * 60,
            "Limit": 60,
            "Fields": "ProviderIds",
            "SortBy": "DateCreated",
            "SortOrder": "Descending",
        },
    )
    return [
        legacy.media_item(x) for x in result.get("Items", []) if media_visible(actor, x)
    ]


@router.get("/home")
async def home(actor: Principal = Depends(resolve_request)):
    user = user_id(actor)

    async def group(suffix, params):
        try:
            data = await legacy.call(
                "jellyfin", f"/Users/{user}/Items/{suffix}", params=params
            )
            values = data if isinstance(data, list) else data.get("Items", [])
            return {
                "items": [
                    legacy.media_item(x) for x in values if media_visible(actor, x)
                ],
                "error": None,
            }
        except HTTPException as exc:
            return {"items": [], "error": exc.detail}

    resume, latest = await asyncio.gather(
        group("Resume", {"Limit": 12, "MediaTypes": "Video"}),
        group("Latest", {"Limit": 12, "IncludeItemTypes": "Movie,Episode"}),
    )
    from ..progress import ProgressStore
    from ..playback import entitled_item

    history = ProgressStore(auth_store().path).list_progress(actor)
    by_id = {row["item_id"]: row for row in history}
    platform = []
    semaphore = asyncio.Semaphore(4)

    async def entry(row):
        if row["finished"] or row["position_ticks"] <= 0:
            return None
        async with semaphore:
            try:
                item = await entitled_item(actor, row["item_id"])
                item = {
                    **item,
                    "RunTimeTicks": row["duration_ticks"]
                    or item.get("RunTimeTicks", 0),
                    "UserData": {
                        **item.get("UserData", {}),
                        "PlaybackPositionTicks": row["position_ticks"],
                        "Played": False,
                    },
                }
                return legacy.media_item(item)
            except HTTPException:
                return None

    platform = [
        item
        for item in await asyncio.gather(*(entry(row) for row in history[:12]))
        if item
    ]
    ids = {item["id"] for item in platform}
    resume["items"] = (
        platform
        + [
            item
            for item in resume["items"]
            if item["id"] not in ids and not by_id.get(item["id"], {}).get("finished")
        ]
    )[:12]
    return {"resume": resume, "latest": latest}


@router.get("/library/{item_id}/episodes")
async def episodes(item_id: str, actor: Principal = Depends(resolve_request)):
    if not re.fullmatch(r"[a-fA-F0-9-]{1,64}", item_id):
        raise HTTPException(422, "媒体编号无效")
    user = user_id(actor)
    item = await legacy.call("jellyfin", f"/Users/{user}/Items/{item_id}")
    if item.get("Type") != "Series" or not media_visible(actor, item):
        raise HTTPException(403, "不能访问此剧集")
    result = await legacy.call(
        "jellyfin", f"/Shows/{item_id}/Episodes", params={"userId": user}
    )
    inherited = item.get("OfficialRating") or item.get("CustomRating")
    return [
        legacy.media_item(x)
        for x in result.get("Items", [])
        if media_visible(actor, x, inherited)
    ]


@router.get("/notifications", response_model=list[NotificationRecord])
def notifications(actor: Principal = Depends(resolve_request)):
    from ..personal import PersonalStore

    return PersonalStore(auth_store().path).notifications(actor)


@router.get("/events")
def events(
    request: Request,
    after: int = Query(default=0, ge=0),
    actor: Principal = Depends(resolve_request),
):
    path = auth_store().path
    bearer = request.headers.get("authorization", "")
    token = (
        bearer[7:]
        if bearer.startswith("Bearer ")
        else request.cookies.get("cinema_session", "")
    )

    async def stream():
        try:
            cursor = max(after, int(request.headers.get("last-event-id", "0")))
        except ValueError:
            cursor = after
        while not await request.is_disconnected():
            if auth_store().resolve(token) is None:
                break
            with closing(connect(path)) as con:
                rows = con.execute(
                    "SELECT * FROM family_events WHERE recipient_id=? AND sequence>? ORDER BY sequence LIMIT 100",
                    (actor.user_id, cursor),
                ).fetchall()
            for row in rows:
                cursor = row["sequence"]
                from ..personal import PersonalStore

                with closing(connect(path)) as con:
                    if not PersonalStore(path).event_visible(con, actor, row):
                        continue
                yield f'id: {cursor}\nevent: {row["kind"]}\ndata: {json.dumps(dict(row))}\n\n'
            if not rows:
                yield ": heartbeat\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
