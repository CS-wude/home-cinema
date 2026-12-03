import asyncio
import time
from urllib.parse import urlencode
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from ..contracts import OfflineGrant
from ..auth import Principal, stored_jellyfin_id
from ..offline import OfflineStore
from .. import playback, components
from ..config import current_settings, Settings
from .auth import resolve_request, store

router = APIRouter(prefix="/api/v1", tags=["offline"])


def repo():
    return OfflineStore(store().path)


def device(request, expected=None):
    with store().transaction() as con:
        row = con.execute(
            "SELECT device_id FROM sessions WHERE id=?", (request.state.session_id,)
        ).fetchone()
    if row is None or expected is not None and row["device_id"] != expected:
        raise HTTPException(403, "设备与登录会话不匹配")
    return row["device_id"]


def require_registration_session(con, request, actor, device_id):
    session = con.execute(
        """SELECT 1 FROM sessions s JOIN members m ON m.id=s.user_id
        WHERE s.id=? AND s.user_id=? AND s.device_id=? AND s.revoked=0 AND s.expires_at>?
        AND m.active=1 AND m.policy_revision=s.policy_revision AND m.policy_revision=?""",
        (
            request.state.session_id,
            actor.user_id,
            device_id,
            time.time(),
            actor.policy_revision,
        ),
    ).fetchone()
    if session is None:
        raise HTTPException(403, "设备会话已失效")


class Grant(BaseModel):
    media_source_id: str | None = Field(None, min_length=1, max_length=200)
    item_id: str = Field(min_length=1, max_length=64)
    device_id: str = Field(pattern="^[a-zA-Z0-9_-]{1,200}$")


class Push(BaseModel):
    device_id: str = Field(pattern="^[a-zA-Z0-9_-]{1,200}$")
    token: str = Field(min_length=1, max_length=4096)
    platform: str = Field(pattern="^(android|ios)$")


@router.post("/offline/grants", status_code=201, response_model=OfflineGrant)
async def grant(
    body: Grant, request: Request, actor: Principal = Depends(resolve_request)
):
    device(request, body.device_id)
    id = stored_jellyfin_id(body.item_id)
    if not id:
        raise HTTPException(422, "媒体编号无效")
    await playback.entitled_item(actor, id)
    info = await components.call(
        "jellyfin",
        f"/Items/{id}/PlaybackInfo",
        method="POST",
        payload={
            "UserId": actor.jellyfin_user_id,
            "EnableDirectPlay": True,
            "EnableDirectStream": False,
            "EnableTranscoding": False,
            "DeviceProfile": playback.PROFILE,
        },
    )
    source = next(
        (
            s
            for s in info.get("MediaSources", [])
            if playback.supports_direct(s)
            and s.get("Id")
            and (body.media_source_id is None or s["Id"] == body.media_source_id)
        ),
        None,
    )
    if source is None:
        raise HTTPException(409, "此版本无法直接离线保存，请选择可直放版本")
    url = playback.upstream_url(
        id,
        f"/Videos/{id}/stream?"
        + urlencode({"static": "true", "mediaSourceId": source["Id"]}),
    )
    settings = current_settings.get() or Settings.from_env()
    try:
        return repo().grant(
            actor,
            id,
            body.device_id,
            url,
            ttl=settings.offline_grant_ttl_seconds,
            explicit_version=body.media_source_id is not None,
        )
    except PermissionError:
        raise HTTPException(403, "媒体账号绑定无效")
    except ValueError:
        raise HTTPException(409, "离线配额不足或设备编号无效")


@router.get("/offline/grants", response_model=list[OfflineGrant])
async def grants(request: Request, actor: Principal = Depends(resolve_request)):
    current = device(request)
    result = []
    for row in repo().list_for(actor):
        if row["device_id"] != current:
            continue
        try:
            await playback.entitled_item(actor, row["item_id"])
        except HTTPException as exc:
            if exc.status_code in (401, 403, 404):
                continue
            raise
        result.append(row)
    return result


@router.get("/offline/grants/{id}", response_model=OfflineGrant)
async def get(id: str, request: Request, actor: Principal = Depends(resolve_request)):
    current = device(request)
    s = repo()
    rows = [r for r in s.list_for(actor) if r["id"] == id and r["device_id"] == current]
    if not rows:
        raise HTTPException(404, "离线授权不存在")
    if rows[0]["state"] == "failed":
        return rows[0]
    try:
        s.authorize(actor, id, rows[0]["device_id"])
    except PermissionError:
        raise HTTPException(403, "离线授权已失效")
    await playback.entitled_item(actor, rows[0]["item_id"])
    return rows[0]


@router.delete("/offline/grants/{id}", status_code=204)
def revoke(id: str, actor: Principal = Depends(resolve_request)):
    try:
        repo().revoke(actor, id)
    except PermissionError:
        raise HTTPException(404, "离线授权不存在")


@router.head("/offline/grants/{id}/download")
@router.get("/offline/grants/{id}/download")
async def download(
    id: str,
    device_id: str,
    request: Request,
    actor: Principal = Depends(resolve_request),
):
    device(request, device_id)
    s = repo()
    try:
        row = s.authorize(actor, id, device_id)
    except PermissionError:
        raise HTTPException(403, "离线授权已失效")
    await playback.entitled_item(actor, row["item_id"])
    path = s.cache / row["id"]
    if (
        row["state"] != "ready"
        or not path.is_file()
        or path.stat().st_size != row["byte_length"]
    ):
        raise HTTPException(409, "离线文件尚未准备好")
    size = row["byte_length"]
    start, end = 0, size - 1
    status = 200
    if request.headers.get("range"):
        import re

        match = re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers["range"])
        if not match:
            raise HTTPException(
                416, "字节范围无效", headers={"Content-Range": f"bytes */{size}"}
            )
        start = int(match[1])
        end = min(int(match[2]), end) if match[2] else end
        status = 206
        if start > end or start >= size:
            raise HTTPException(
                416, "字节范围无效", headers={"Content-Range": f"bytes */{size}"}
            )
    headers = {
        "Cache-Control": "private, no-store",
        "Accept-Ranges": "bytes",
        "Content-Length": str(end - start + 1),
        "ETag": '"' + row["content_hash"] + '"',
        "Content-Type": "application/octet-stream",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        return Response(status_code=status, headers=headers)

    async def chunks():
        left = end - start + 1
        with path.open("rb") as file:
            file.seek(start)
            while left:
                try:
                    s.authorize(actor, id, device_id)
                except PermissionError:
                    return
                chunk = await asyncio.to_thread(file.read, min(left, 1024 * 1024))
                if not chunk:
                    return
                left -= len(chunk)
                yield chunk

    return StreamingResponse(chunks(), status_code=status, headers=headers)


@router.post("/devices/push")
def register(body: Push, request: Request, actor: Principal = Depends(resolve_request)):
    device(request, body.device_id)
    import re
    from ..push import capabilities

    if not re.fullmatch(r"Expo(?:nent)?PushToken\[[a-zA-Z0-9_-]+\]", body.token):
        raise HTTPException(422, "推送令牌格式无效")
    s = repo()
    with s.transaction() as con:
        require_registration_session(con, request, actor, body.device_id)
        con.execute(
            "INSERT INTO push_devices VALUES(?,?,?,?,?) ON CONFLICT(user_id,device_id) DO UPDATE SET platform=excluded.platform,token_cipher=excluded.token_cipher",
            (
                actor.user_id,
                body.device_id,
                body.platform,
                s.encrypt({"token": body.token}),
                time.time(),
            ),
        )
    return {"registered": True, "delivery_enabled": capabilities()["native_enabled"]}


@router.delete("/devices/push/{device_id}", status_code=204)
def unregister(
    device_id: str, request: Request, actor: Principal = Depends(resolve_request)
):
    device(request, device_id)
    s = repo()
    with s.transaction() as con:
        s.actor(con, actor)
        con.execute(
            "DELETE FROM push_devices WHERE user_id=? AND device_id=?",
            (actor.user_id, device_id),
        )
