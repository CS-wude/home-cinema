"""Version/track inspection and explicit administrator maintenance."""

import base64, json, os, shutil, time, uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..auth import Principal
from ..storage import StorageStore, safe_path
from .. import playback, components
from ..subscriptions import media_key
from .auth import resolve_request, require_member_admin, store

router = APIRouter(prefix="/api/v1", tags=["library-maintenance"])


def repo():
    return StorageStore(store().path)


def roots():
    try:
        return [
            Path(x).resolve()
            for x in json.loads(os.getenv("CINEMA_LIBRARY_ROOTS", "[]"))
            if Path(x).is_absolute()
        ]
    except (ValueError, TypeError):
        return []


def audit(actor, item, action):
    with repo().transaction() as con:
        con.execute(
            "INSERT INTO library_audit VALUES(?,?,?,?,?)",
            (uuid.uuid4().hex, actor.user_id, item, action, time.time()),
        )


@router.get("/library/{id}/versions")
async def versions(id: str, actor: Principal = Depends(resolve_request)):
    item = await playback.entitled_item(actor, id)
    info = await components.call(
        "jellyfin",
        f"/Items/{id}/PlaybackInfo",
        method="POST",
        payload={
            "UserId": actor.jellyfin_user_id,
            "DeviceProfile": playback.PROFILE,
            "EnableTranscoding": False,
        },
    )
    return [
        {
            "id": s.get("Id"),
            "name": s.get("Name", "版本"),
            "container": s.get("Container"),
            "size": s.get("Size"),
            "runtime_ticks": s.get("RunTimeTicks"),
            "direct_play": bool(playback.supports_direct(s)),
            "tracks": [x.model_dump() for x in playback.tracks_for(s)],
        }
        for s in info.get("MediaSources", [])
    ]


@router.get("/admin/storage")
def storage(actor: Principal = Depends(require_member_admin)):
    values = []
    for root in roots():
        try:
            usage = shutil.disk_usage(root)
            values.append(
                {
                    "path": str(root),
                    "readable": os.access(root, os.R_OK),
                    "writable": os.access(root, os.W_OK),
                    "free_bytes": usage.free,
                    "total_bytes": usage.total,
                }
            )
        except OSError:
            values.append(
                {
                    "path": str(root),
                    "readable": False,
                    "writable": False,
                    "error": "目录不可用",
                }
            )
    return {"roots": values, "retained": repo().list_retained(actor)}


class Cleanup(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=100)


class Revision(BaseModel):
    revision: int = Field(ge=1, strict=True)


@router.post("/admin/storage/preview")
async def preview(body: Cleanup, actor: Principal = Depends(require_member_admin)):
    files = []
    identities = []
    configured = roots()
    selected_root = None
    s = repo()
    for id in body.item_ids:
        if not playback.stored_jellyfin_id(id):
            raise HTTPException(422, "媒体编号无效")
        item = await playback.entitled_item(actor, id)
        if item.get("Type") not in ("Movie", "Episode"):
            raise HTTPException(409, "仅能隔离独立媒体文件")
        provider_item = item
        if item.get("Type") == "Episode":
            if not item.get("SeriesId"):
                raise HTTPException(409, "缺少剧集身份，不能安全清理")
            provider_item = await playback.entitled_item(
                actor, item["SeriesId"], allow_series=True
            )
            if provider_item.get("Type") != "Series":
                raise HTTPException(409, "父级作品类型不一致，不能安全清理")
        provider = provider_item.get("ProviderIds") or {}
        verified = False
        with s.transaction() as con:
            for kind, name in (
                [("tv", "Tvdb")]
                if item.get("Type") == "Episode"
                else [("movie", "Tmdb")]
            ):
                external = next(
                    (v for k, v in provider.items() if k.casefold() == name.casefold()),
                    None,
                )
                if external:
                    try:
                        key = media_key(
                            {
                                "kind": kind,
                                "provider": name.lower(),
                                "external_id": str(external),
                            }
                        )
                    except ValueError:
                        continue
                    verified = True
                    identities.append(key)
                    if con.execute(
                        "SELECT 1 FROM subscriptions WHERE active=1 AND media_key=?",
                        (key,),
                    ).fetchone():
                        raise HTTPException(
                            409, "作品仍有有效家庭订阅，不能清理共享文件"
                        )
        if not verified:
            raise HTTPException(409, "作品缺少可核对的提供方编号，不能安全清理")
        try:
            path = safe_path(item.get("Path", ""), configured)
        except ValueError:
            raise HTTPException(409, "媒体路径未在管理员配置的可维护目录中")
        root = next((r for r in configured if path.is_relative_to(r)), None)
        if selected_root is not None and root != selected_root:
            raise HTTPException(409, "每次请选择同一媒体目录")
        selected_root = root
        files.append(str(path))
    try:
        return s.preview_cleanup(
            actor, selected_root, files, allowed_roots=configured, media_keys=identities
        )
    except (ValueError, OSError):
        raise HTTPException(409, "文件已变化或无法安全预览")


@router.post("/admin/storage/{id}/apply")
def apply(id: str, body: Revision, actor: Principal = Depends(require_member_admin)):
    try:
        return repo().apply_cleanup(actor, id, body.revision, allowed_roots=roots())
    except (ValueError, OSError):
        raise HTTPException(409, "预览过期、文件已变化或目录不可写，请重新预览")


@router.post("/admin/storage/{id}/restore")
def restore(id: str, actor: Principal = Depends(require_member_admin)):
    try:
        return repo().restore(actor, id, allowed_roots=roots())
    except (ValueError, OSError):
        raise HTTPException(409, "恢复位置有冲突或原目录不可写")


class Subtitle(BaseModel):
    format: str = Field(pattern="^(srt|vtt)$")
    language: str = Field(pattern="^[a-z]{2,3}$")
    text: str = Field(min_length=1, max_length=1000000)
    forced: bool = False


@router.post("/admin/library/{id}/subtitles", status_code=201)
async def subtitle(
    id: str, body: Subtitle, actor: Principal = Depends(require_member_admin)
):
    await playback.entitled_item(actor, id)
    text = body.text.replace("\r\n", "\n")
    if (
        "\x00" in text
        or ("-->" not in text)
        or body.format == "vtt"
        and not text.lstrip().startswith("WEBVTT")
    ):
        raise HTTPException(422, "字幕格式无效")
    await components.call(
        "jellyfin",
        f"/Videos/{id}/Subtitles",
        method="POST",
        payload={
            "Language": body.language,
            "Format": body.format,
            "IsForced": body.forced,
            "Data": base64.b64encode(text.encode()).decode(),
        },
    )
    audit(actor, id, "subtitle.upload")
    return {"uploaded": True}


class Mapping(BaseModel):
    kind: str = Field(pattern="^(tv|movie)$")
    external_id: int = Field(gt=0)


@router.put("/admin/library/{id}/identity")
async def mapping(
    id: str, body: Mapping, actor: Principal = Depends(require_member_admin)
):
    from .family import lookup

    item = await playback.entitled_item(actor, id, allow_series=True)
    await lookup(body.kind, body.external_id)
    if (body.kind == "tv" and item.get("Type") != "Series") or (
        body.kind == "movie" and item.get("Type") != "Movie"
    ):
        raise HTTPException(409, "作品类型不一致")
    item["ProviderIds"] = {
        **item.get("ProviderIds", {}),
        ("Tvdb" if body.kind == "tv" else "Tmdb"): str(body.external_id),
    }
    await components.call("jellyfin", f"/Items/{id}", method="POST", payload=item)
    audit(actor, id, "identity.correct")
    return {"updated": True}
