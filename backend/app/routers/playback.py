"""Platform playback endpoints and authenticated Jellyfin media proxy."""

from urllib.parse import urlsplit

import httpx
from anyio import CancelScope
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from .. import components, playback
from ..auth import Principal
from .auth import resolve_request

router = APIRouter(prefix=playback.PREFIX, tags=["playback"])

MEDIA_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
}
HLS_TYPES = {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl"}
BINARY_TYPES = {"application/octet-stream", "application/mp4", "text/vtt"}
MANIFEST_LIMIT = 2 * 1024 * 1024


def stream_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(30, connect=5),
        headers={
            "X-Emby-Token": components.setting("jellyfin", "api_key"),
            "Accept-Encoding": "identity",
        },
    )


async def close_upstream(client: httpx.AsyncClient, upstream: httpx.Response | None):
    with CancelScope(shield=True):
        try:
            if upstream is not None:
                await upstream.aclose()
        finally:
            await client.aclose()


class MediaStream(StreamingResponse):
    def __init__(
        self, client: httpx.AsyncClient, upstream: httpx.Response, headers: dict
    ):
        self.client = client
        self.upstream = upstream
        super().__init__(
            self.chunks(), status_code=upstream.status_code, headers=headers
        )

    async def chunks(self):
        try:
            async for chunk in self.upstream.aiter_raw():
                yield chunk
        finally:
            await close_upstream(self.client, self.upstream)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Starlette can disconnect before iteration or while sending a yielded chunk.
            await close_upstream(self.client, self.upstream)


async def read_manifest(upstream: httpx.Response):
    body = bytearray()
    async for chunk in upstream.aiter_bytes():
        if len(body) + len(chunk) > MANIFEST_LIMIT:
            raise HTTPException(502, "媒体服务 HLS 清单过大")
        body.extend(chunk)
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(502, "媒体服务 HLS 清单编码无效") from exc


async def proxy(request: Request, session: dict, path: str) -> Response:
    url = playback.upstream_url(session["item_id"], path)
    playlist = urlsplit(url).path.lower().endswith(".m3u8")
    headers = {}
    if not playlist and (byte_range := request.headers.get("range")):
        headers["Range"] = byte_range

    client = stream_client()
    upstream = None
    stream = None
    try:
        outgoing = client.build_request(
            "GET" if playlist else request.method, url, headers=headers
        )
        upstream = await client.send(outgoing, stream=True, follow_redirects=False)
        status = upstream.status_code
        if status == 416 and not playlist:
            response_headers = MEDIA_HEADERS.copy()
            if "content-range" in upstream.headers:
                response_headers["Content-Range"] = upstream.headers["content-range"]
            return Response(status_code=416, headers=response_headers)
        if (
            status not in (200, 206)
            or upstream.headers.get("content-encoding", "identity") != "identity"
        ):
            raise HTTPException(502, "媒体服务未返回可用的播放内容")

        mime = upstream.headers.get("content-type", "").split(";", 1)[0].lower()
        if playlist or mime in HLS_TYPES:
            if status != 200:
                raise HTTPException(502, "媒体服务返回不完整的 HLS 清单")
            body = playback.rewrite_manifest(
                await read_manifest(upstream), session, url
            )
            response = Response(
                body, headers=MEDIA_HEADERS, media_type="application/vnd.apple.mpegurl"
            )
            if request.method == "HEAD":
                response.body = b""
            return response

        if not mime.startswith(("video/", "audio/")) and mime not in BINARY_TYPES:
            raise HTTPException(502, "媒体服务返回不支持的内容类型")
        response_headers = MEDIA_HEADERS | {"Content-Type": mime}
        for header in ("accept-ranges", "content-range", "content-length"):
            if header in upstream.headers:
                response_headers[header] = upstream.headers[header]
        if status == 206 and "content-range" not in response_headers:
            raise HTTPException(502, "媒体服务未返回有效的字节范围")
        if request.method == "HEAD":
            return Response(status_code=status, headers=response_headers)
        stream = MediaStream(client, upstream, response_headers)
        return stream
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "媒体服务响应超时") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "媒体服务连接失败") from exc
    finally:
        if stream is None:
            await close_upstream(client, upstream)


@router.post("/sessions", response_model=playback.PlaybackSession, status_code=201)
async def start(
    body: playback.PlaybackStart,
    response: Response,
    actor: Principal = Depends(resolve_request),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await playback.start_playback(actor, body)


@router.delete("/sessions/{session_id}", status_code=204)
def revoke(session_id: str, actor: Principal = Depends(resolve_request)):
    playback.revoke_session(session_id, actor)


@router.head("/{session_id}/manifest", response_class=Response)
@router.get("/{session_id}/manifest", response_class=Response)
async def manifest(
    session_id: str, request: Request, actor: Principal = Depends(resolve_request)
):
    session = await playback.get_authorized_session(session_id, actor)
    return await proxy(request, session, session["upstream_path"])


@router.head("/{session_id}/assets/{asset_id}", response_class=Response)
@router.get("/{session_id}/assets/{asset_id}", response_class=Response)
async def asset(
    session_id: str,
    asset_id: str,
    request: Request,
    actor: Principal = Depends(resolve_request),
):
    session = await playback.get_authorized_session(session_id, actor)
    return await proxy(request, session, playback.load_asset(session_id, asset_id))
