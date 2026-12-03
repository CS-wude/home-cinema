from urllib.parse import quote
import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from ..auth import Principal, stored_jellyfin_id
from .. import components, playback
from .auth import resolve_request

router = APIRouter(prefix="/api/v1/library", tags=["media-images"])


def image_client():
    return httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False)


@router.get("/{id}/image")
async def image(id: str, actor: Principal = Depends(resolve_request)):
    id = stored_jellyfin_id(id)
    if not id:
        raise HTTPException(422, "媒体编号无效")
    await playback.entitled_item(actor, id, allow_series=True)
    try:
        async with image_client() as client:
            async with client.stream(
                "GET",
                components.config("jellyfin") + f"/Items/{quote(id)}/Images/Primary",
                params={"maxWidth": 500, "quality": 80},
                headers={"X-Emby-Token": components.setting("jellyfin", "api_key")},
            ) as upstream:
                mime = upstream.headers.get("content-type", "").split(";")[0].lower()
                if upstream.status_code != 200 or mime not in (
                    "image/jpeg",
                    "image/png",
                    "image/webp",
                ):
                    raise HTTPException(404, "暂无可用海报")
                data = bytearray()
                async for block in upstream.aiter_bytes():
                    data.extend(block)
                    if len(data) > 10 * 1024**2:
                        raise HTTPException(502, "海报数据过大")
        return Response(
            bytes(data),
            media_type=mime,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except httpx.HTTPError:
        raise HTTPException(502, "海报暂时不可用")
