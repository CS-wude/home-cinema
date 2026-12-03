"""Negotiate Jellyfin playback and authorize every platform media request."""

import hashlib
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import components
from .auth import Principal, stored_jellyfin_id
from .db import connect
from .routers.auth import store
from .routers.family import media_visible

PREFIX = "/api/v1/playback"
SESSION_TTL = timedelta(hours=2)
SAFE_MEDIA_PATH = re.compile(
    r"/Videos/([0-9a-f-]+)/(?:stream(?:\.[a-z0-9]+)?|(?:master|main|live)\.m3u8"
    r"|hls1/[a-z0-9_-]+/-?[0-9]+\.[a-z0-9]+"
    r"|[a-z0-9_-]+/Subtitles/\d+/(?:subtitles\.m3u8|(?:\d+/)?Stream\.[a-z0-9]+))",
    re.I,
)
MEDIA_TYPES = {"Movie", "Episode"}
PROFILE = {
    "Name": "Home Cinema",
    "MaxStreamingBitrate": 30_000_000,
    "MaxStaticBitrate": 100_000_000,
    "DirectPlayProfiles": [
        {
            "Type": "Video",
            "Container": "mp4,m4v",
            "VideoCodec": "h264",
            "AudioCodec": "aac",
        },
        {
            "Type": "Video",
            "Container": "webm",
            "VideoCodec": "vp8,vp9",
            "AudioCodec": "opus,vorbis",
        },
    ],
    "TranscodingProfiles": [
        {
            "Type": "Video",
            "Container": "ts",
            "Protocol": "hls",
            "Context": "Streaming",
            "VideoCodec": "h264",
            "AudioCodec": "aac",
            "MaxAudioChannels": "2",
            "EnableSubtitlesInManifest": True,
        },
    ],
    "SubtitleProfiles": [
        {"Format": "vtt", "Method": "Encode"},
        {"Format": "srt", "Method": "Encode"},
        {"Format": "subrip", "Method": "Encode"},
        {"Format": "ass", "Method": "Encode"},
        {"Format": "pgssub", "Method": "Encode"},
    ],
}


class PlaybackStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=64)
    device_id: str = Field(min_length=1, max_length=200)
    media_source_id: str | None = Field(None, min_length=1, max_length=200)
    audio_index: int | None = Field(None, ge=0, strict=True)
    subtitle_index: int | None = Field(None, ge=-1, strict=True)
    start_ticks: int = Field(0, ge=0, le=2**53 - 1, strict=True)


class PlaybackTrack(BaseModel):
    index: int
    type: Literal["audio", "subtitle"]
    language: str | None = None
    title: str | None = None
    codec: str | None = None


class PlaybackSession(BaseModel):
    media_source_id: str
    id: str
    user_id: str
    item_id: str
    device_id: str
    expires_at: datetime
    manifest_path: str
    mode: Literal["direct", "hls"]
    tracks: list[PlaybackTrack]
    position_ticks: int


def database_path():
    return store().path


def denial():
    return HTTPException(403, "不能访问此媒体")


async def scoped_lookup(path: str, *, params=None):
    try:
        return await components.call("jellyfin", path, params=params)
    except HTTPException as exc:
        upstream_error = exc.__cause__ or exc.__context__
        if exc.status_code in (401, 403, 404) or (
            isinstance(upstream_error, httpx.HTTPStatusError)
            and upstream_error.response.status_code in (401, 403, 404)
        ):
            return {}
        raise


async def user_item(user: str, item_id: str):
    # Jellyfin's ID-filtered list can skip library-folder scoping. The individual
    # item endpoint resolves the supplied user and checks standalone visibility.
    item = await scoped_lookup(f"/Items/{item_id}", params={"userId": user})
    return item if stored_jellyfin_id(item.get("Id")) == item_id else None


async def entitled_item(actor: Principal, item_id: str, *, allow_series=False):
    user = stored_jellyfin_id(actor.jellyfin_user_id)
    if not user:
        raise denial()
    mapped = await scoped_lookup(f"/Users/{user}")
    policy = mapped.get("Policy") or {}
    if (
        stored_jellyfin_id(mapped.get("Id")) != user
        or policy.get("IsDisabled") is not False
        or policy.get("EnableMediaPlayback") is not True
    ):
        raise denial()
    item = await user_item(user, item_id)
    if not item or item.get("Type") not in (
        MEDIA_TYPES | ({"Series"} if allow_series else set())
    ):
        raise denial()
    inherited = None
    if actor.role == "child" and item.get("Type") == "Episode":
        if not (item.get("OfficialRating") or item.get("CustomRating")):
            series_id = stored_jellyfin_id(item.get("SeriesId"))
            series = await user_item(user, series_id) if series_id else None
            if series and series.get("Type") == "Series":
                inherited = series.get("OfficialRating") or series.get("CustomRating")
    if not media_visible(actor, item, inherited):
        raise denial()
    return item


def upstream_url(item_id: str, reference: str, *, parent: str | None = None) -> str:
    """Validate a negotiated URI or a Jellyfin playlist reference for this one item."""
    invalid = HTTPException(502, "媒体服务返回不安全的播放地址")
    if (
        not reference
        or len(reference) > 8192
        or reference.startswith("//")
        or any(c.isspace() for c in reference)
        or "\\" in reference
    ):
        raise invalid
    try:
        base = urlsplit(components.config("jellyfin"))
        target = urlsplit(reference)
        if base.username or base.password or base.query or base.fragment:
            raise invalid
        if target.scheme or target.netloc:
            if (
                (target.scheme, target.hostname, target.port)
                != (base.scheme, base.hostname, base.port)
                or target.username
                or target.password
            ):
                raise invalid
        elif target.path.lower().startswith("/videos/"):
            target = urlsplit(
                urlunsplit(
                    (
                        base.scheme,
                        base.netloc,
                        base.path + target.path,
                        target.query,
                        target.fragment,
                    )
                )
            )
        else:
            target = urlsplit(urljoin(parent or base.geturl() + "/", reference))
    except ValueError as exc:
        raise invalid from exc

    # Inspect the original path too, since urljoin normalizes dot segments.
    if any(segment in {".", ".."} for segment in urlsplit(reference).path.split("/")):
        raise invalid
    if target.fragment or not target.path.startswith(base.path + "/"):
        raise invalid
    relative = target.path[len(base.path) :]
    route = SAFE_MEDIA_PATH.fullmatch(relative)
    if not route or stored_jellyfin_id(route[1]) != item_id:
        raise invalid
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(target.query, keep_blank_values=True)
            if key.casefold() not in {"api_key", "apikey", "x-emby-token", "token"}
        ]
    )
    return urlunsplit((base.scheme, base.netloc, target.path, query, ""))


def session_path(session_id: str) -> str:
    return f"{PREFIX}/{session_id}"


def tracks_for(source: dict) -> list[PlaybackTrack]:
    tracks = []
    for stream in source.get("MediaStreams", []):
        kind = str(stream.get("Type", "")).lower()
        index = stream.get("Index")
        if kind not in {"audio", "subtitle"} or type(index) is not int or index < 0:
            continue
        tracks.append(
            PlaybackTrack(
                index=index,
                type=kind,
                language=stream.get("Language"),
                title=stream.get("DisplayTitle") or stream.get("Title"),
                codec=stream.get("Codec"),
            )
        )
    return tracks


def supports_direct(source: dict):
    return source.get("SupportsDirectPlay") and source.get("Protocol") == "File"


def supports_hls(source: dict):
    return source.get("SupportsTranscoding") and source.get("TranscodingUrl")


def verified_track_url(upstream: str, source: dict, body: PlaybackStart) -> str:
    parsed = urlsplit(upstream)
    fields = {}
    relevant = {
        "mediasourceid",
        "audiostreamindex",
        "subtitlestreamindex",
        "subtitlemethod",
        "params",
    }
    invalid = HTTPException(409, "媒体服务未确认所选轨道")
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        key = key.casefold()
        if key in relevant:
            if key in fields or key == "params":
                raise invalid
            fields[key] = value
    if fields.get("mediasourceid") != source["Id"]:
        raise invalid

    if body.audio_index is not None and (
        type(source.get("DefaultAudioStreamIndex")) is not int
        or source["DefaultAudioStreamIndex"] != body.audio_index
        or fields.get("audiostreamindex") != str(body.audio_index)
    ):
        raise invalid

    if body.subtitle_index is None:
        return upstream
    if (
        type(source.get("DefaultSubtitleStreamIndex")) is not int
        or source["DefaultSubtitleStreamIndex"] != body.subtitle_index
    ):
        raise invalid
    if body.subtitle_index >= 0:
        if (
            fields.get("subtitlestreamindex") != str(body.subtitle_index)
            or fields.get("subtitlemethod", "").casefold() != "encode"
        ):
            raise invalid
        return upstream

    # Jellyfin's URL builder omits the disabled index (-1). Make it explicit so
    # the proxy can recognize the negotiated off state in nested playlists.
    if fields.get("subtitlestreamindex") not in (None, "", "-1"):
        raise invalid
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() != "subtitlestreamindex"
    ]
    query.append(("SubtitleStreamIndex", "-1"))
    return parsed._replace(query=urlencode(query)).geturl()


async def start_playback(actor: Principal, body: PlaybackStart) -> PlaybackSession:
    item_id = stored_jellyfin_id(body.item_id)
    if not item_id:
        raise HTTPException(422, "媒体编号无效")
    await entitled_item(actor, item_id)
    user = stored_jellyfin_id(actor.jellyfin_user_id)
    # The profile and request may disable direct play, but only Jellyfin can enable it.
    force_hls = body.audio_index is not None or body.subtitle_index is not None
    payload = {
        "UserId": user,
        "DeviceProfile": PROFILE,
        "EnableDirectPlay": True,
        "EnableDirectStream": False,
        "EnableTranscoding": True,
        # Retain a media timeline starting at zero so both modes use the same seek contract.
        "StartTimeTicks": 0,
    }
    path = f"/Items/{item_id}/PlaybackInfo"
    info = await components.call("jellyfin", path, method="POST", payload=payload)
    sources = info.get("MediaSources", [])
    if not sources or info.get("ErrorCode"):
        raise HTTPException(409, "媒体服务没有可播放版本")
    source = next(
        (
            row
            for row in sources
            if (body.media_source_id is None or row.get("Id") == body.media_source_id)
            and (supports_direct(row) or supports_hls(row))
        ),
        None,
    )
    if source is None:
        raise HTTPException(409, "媒体服务没有可用的直放或转码路径")
    source_id = source.get("Id")
    if not isinstance(source_id, str) or not source_id:
        raise HTTPException(502, "媒体版本标识无效")
    tracks = tracks_for(source)
    for kind, index in (("audio", body.audio_index), ("subtitle", body.subtitle_index)):
        if index not in (None, -1) and not any(
            t.type == kind and t.index == index for t in tracks
        ):
            raise HTTPException(422, "音轨或字幕编号无效")
    if force_hls:
        payload["EnableDirectPlay"] = False
        payload["MediaSourceId"] = source_id
        if body.audio_index is not None:
            payload["AudioStreamIndex"] = body.audio_index
        if body.subtitle_index is not None:
            payload["SubtitleStreamIndex"] = body.subtitle_index
            if body.subtitle_index >= 0:
                # Keep an explicit VTT selection on the confirmed Encode path.
                payload["AlwaysBurnInSubtitleWhenTranscoding"] = True
        info = await components.call("jellyfin", path, method="POST", payload=payload)
        source = next(
            (row for row in info.get("MediaSources", []) if row.get("Id") == source_id),
            {},
        )
        if not source or info.get("ErrorCode"):
            raise HTTPException(409, "媒体服务无法切换指定轨道")

    play_id = info.get("PlaySessionId")
    if not force_hls and supports_direct(source):
        mode = "direct"
        query = {"static": "true", "mediaSourceId": source_id}
        if play_id:
            query["playSessionId"] = play_id
        reference = f"/Videos/{item_id}/stream?{urlencode(query)}"
    elif supports_hls(source):
        mode = "hls"
        reference = source["TranscodingUrl"]
    else:
        raise HTTPException(409, "媒体服务没有可用的直放或转码路径")
    upstream = upstream_url(item_id, reference)
    if mode == "hls" and not urlsplit(upstream).path.lower().endswith(".m3u8"):
        raise HTTPException(502, "媒体服务未返回 HLS 播放地址")
    if force_hls:
        upstream = verified_track_url(upstream, source, body)
    session_id = uuid4().hex
    now = datetime.now(UTC)
    expires = now + SESSION_TTL
    with closing(connect(database_path())) as con, con:
        check_member(con, actor)
        con.execute(
            "DELETE FROM playback_sessions WHERE expires_at <= ? AND NOT EXISTS (SELECT 1 FROM playback_progress WHERE session_id=playback_sessions.id)",
            (now.isoformat(),),
        )
        con.execute(
            """INSERT INTO playback_sessions(id,user_id,item_id,device_id,created_at,expires_at,
                 policy_revision,mode,upstream_path,jellyfin_user_id,play_session_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id,
                actor.user_id,
                item_id,
                body.device_id,
                now.isoformat(),
                expires.isoformat(),
                actor.policy_revision,
                mode,
                upstream,
                user,
                play_id,
            ),
        )
    return PlaybackSession(
        media_source_id=source_id,
        id=session_id,
        user_id=actor.user_id,
        item_id=item_id,
        device_id=body.device_id,
        expires_at=expires,
        manifest_path=session_path(session_id) + "/manifest",
        mode=mode,
        tracks=tracks,
        position_ticks=body.start_ticks,
    )


def check_member(con, actor: Principal):
    member = con.execute(
        """SELECT jellyfin_user_id,role,max_rating FROM members
           WHERE id=? AND active=1 AND policy_revision=?""",
        (actor.user_id, actor.policy_revision),
    ).fetchone()
    if (
        member is None
        or member["role"] != actor.role
        or member["max_rating"] != actor.max_rating
        or stored_jellyfin_id(member["jellyfin_user_id"])
        != stored_jellyfin_id(actor.jellyfin_user_id)
    ):
        raise denial()


def session_record(session_id: str, actor: Principal) -> dict:
    with closing(connect(database_path())) as con:
        check_member(con, actor)
        row = con.execute(
            "SELECT * FROM playback_sessions WHERE id=? AND user_id=?",
            (session_id, actor.user_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "播放会话不存在")
    if (
        row["revoked_at"]
        or datetime.fromisoformat(row["expires_at"]) <= datetime.now(UTC)
        or row["policy_revision"] != actor.policy_revision
        or row["jellyfin_user_id"] != stored_jellyfin_id(actor.jellyfin_user_id)
    ):
        raise denial()
    return dict(row)


async def get_authorized_session(session_id: str, actor: Principal) -> dict:
    row = session_record(session_id, actor)
    await entitled_item(actor, row["item_id"])
    # Recheck after upstream I/O in case this session was revoked in the meantime.
    return session_record(session_id, actor)


def revoke_session(session_id: str, actor: Principal):
    with closing(connect(database_path())) as con, con:
        cursor = con.execute(
            "UPDATE playback_sessions SET revoked_at=COALESCE(revoked_at, ?) WHERE id=? AND user_id=?",
            (datetime.now(UTC).isoformat(), session_id, actor.user_id),
        )
        if not cursor.rowcount:
            raise HTTPException(404, "播放会话不存在")
        con.execute("DELETE FROM playback_assets WHERE session_id=?", (session_id,))


def load_asset(session_id: str, asset_id: str) -> str:
    with closing(connect(database_path())) as con:
        row = con.execute(
            "SELECT upstream_path FROM playback_assets WHERE session_id=? AND id=?",
            (session_id, asset_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "播放资源不存在")
    return row["upstream_path"]


NUMBER = r"[0-9]+(?:\.[0-9]+)?"
BYTE_RANGE = r"[0-9]+(?:@[0-9]+)?"
CODEC = (
    r"(?:avc[13]\.[0-9a-fA-F]{6}|"
    r"(?:hvc1|hev1)\.[ABC]?[0-9]{1,2}\.[0-9a-fA-F]{1,8}\.[LH][0-9]{1,3}(?:\.[0-9a-fA-F]{2}){0,6}|"
    r"av01\.[0-2]\.[0-9]{2}[MH](?:\.[0-9]{1,3}){1,8}|vp09(?:\.[0-9]{2}){3,8}|"
    r"mp4a\.[0-9a-fA-F]{2}(?:\.[0-9]{1,3})?|ac-3|ec-3|opus|vp8|vp9|wvtt)"
)
ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"\r\n]*"|[^,"]+)(,|$)')
FLAG_TAGS = {
    "#EXT-X-DISCONTINUITY",
    "#EXT-X-ENDLIST",
    "#EXT-X-INDEPENDENT-SEGMENTS",
    "#EXT-X-GAP",
}
SCALAR_TAGS = {
    "#EXT-X-VERSION": r"[0-9]+",
    "#EXT-X-TARGETDURATION": r"[0-9]+",
    "#EXT-X-MEDIA-SEQUENCE": r"[0-9]+",
    "#EXT-X-DISCONTINUITY-SEQUENCE": r"[0-9]+",
    "#EXT-X-PLAYLIST-TYPE": r"VOD|EVENT",
    "#EXT-X-BYTERANGE": BYTE_RANGE,
}
VARIANT_FIELDS = {
    "BANDWIDTH": r"[0-9]+",
    "AVERAGE-BANDWIDTH": r"[0-9]+",
    "RESOLUTION": r"[0-9]+x[0-9]+",
    "FRAME-RATE": NUMBER,
    "VIDEO-RANGE": r"SDR|HLG|PQ",
    "CODECS": rf'"{CODEC}(?:,{CODEC})*"',
}
RENDITION_TYPES = {"AUDIO", "SUBTITLES", "VIDEO", "CLOSED-CAPTIONS"}


def manifest_fields(value: str) -> dict[str, str]:
    fields = {}
    end = 0
    for match in ATTRIBUTE.finditer(value):
        key, field, _ = match.groups()
        if match.start() != end or key in fields:
            break
        fields[key] = field
        end = match.end()
    if end != len(value) or not fields or value.endswith(","):
        raise HTTPException(502, "媒体服务返回无效的 HLS 属性")
    return fields


def manifest_group(value: str) -> str:
    if len(value) < 3 or not (value.startswith('"') and value.endswith('"')):
        raise HTTPException(502, "媒体服务返回无效的 HLS 轨道分组")
    # Rendition references must agree across tags without revealing original labels.
    return '"' + hashlib.sha256(value.encode()).hexdigest() + '"'


def manifest_uri(value: str, replace) -> str:
    if len(value) < 3 or not (value.startswith('"') and value.endswith('"')):
        raise HTTPException(502, "媒体服务返回无效的 HLS 资源地址")
    return f'"{replace(value[1:-1])}"'


def manifest_tag(line: str, replace, rendition: int, *, hide_subtitles: bool):
    tag, separator, value = line.partition(":")
    if tag in FLAG_TAGS and not separator:
        return tag
    if tag in SCALAR_TAGS and re.fullmatch(SCALAR_TAGS[tag], value):
        return line
    if tag == "#EXTINF":
        duration, comma, _ = value.partition(",")
        if comma and re.fullmatch(NUMBER, duration):
            return f"#EXTINF:{duration},"
    if tag in {"#EXT-X-STREAM-INF", "#EXT-X-I-FRAME-STREAM-INF"}:
        fields = manifest_fields(value)
        output = {
            key: fields[key]
            for key, pattern in VARIANT_FIELDS.items()
            if key in fields and re.fullmatch(pattern, fields[key])
        }
        if "BANDWIDTH" not in output:
            raise HTTPException(502, "媒体服务返回无效的 HLS 码率")
        for key in RENDITION_TYPES:
            if key not in fields or (key == "SUBTITLES" and hide_subtitles):
                continue
            output[key] = (
                "NONE"
                if key == "CLOSED-CAPTIONS" and fields[key] == "NONE"
                else manifest_group(fields[key])
            )
        if tag == "#EXT-X-I-FRAME-STREAM-INF":
            output["URI"] = manifest_uri(fields.get("URI", ""), replace)
        return tag + ":" + ",".join(f"{key}={field}" for key, field in output.items())
    if tag == "#EXT-X-MEDIA":
        fields = manifest_fields(value)
        kind = fields.get("TYPE")
        if kind not in RENDITION_TYPES:
            raise HTTPException(502, "媒体服务返回无效的 HLS 轨道类型")
        if kind == "SUBTITLES" and hide_subtitles:
            return None
        output = {
            "TYPE": kind,
            "GROUP-ID": manifest_group(fields.get("GROUP-ID", "")),
            "NAME": f'"{kind} {rendition}"',
        }
        for key in ("DEFAULT", "AUTOSELECT", "FORCED"):
            if fields.get(key) in {"YES", "NO"}:
                output[key] = fields[key]
        if "URI" in fields:
            output["URI"] = manifest_uri(fields["URI"], replace)
        if kind == "CLOSED-CAPTIONS":
            instream = fields.get("INSTREAM-ID", "")
            if not re.fullmatch(
                r'"(?:CC[1-4]|SERVICE(?:[1-9]|[1-5][0-9]|6[0-3]))"', instream
            ):
                raise HTTPException(502, "媒体服务返回无效的 HLS 字幕轨道")
            output["INSTREAM-ID"] = instream
        return tag + ":" + ",".join(f"{key}={field}" for key, field in output.items())
    if tag == "#EXT-X-MAP":
        fields = manifest_fields(value)
        uri = manifest_uri(fields.get("URI", ""), replace)
        byte_range = fields.get("BYTERANGE")
        if byte_range is not None:
            if not re.fullmatch(rf'"{BYTE_RANGE}"', byte_range):
                raise HTTPException(502, "媒体服务返回无效的 HLS 字节范围")
            return f"{tag}:URI={uri},BYTERANGE={byte_range}"
        return f"{tag}:URI={uri}"
    if tag in {
        "#EXT-X-DEFINE",
        "#EXT-X-CONTENT-STEERING",
        "#EXT-X-KEY",
        "#EXT-X-SESSION-KEY",
    }:
        raise HTTPException(502, "媒体服务使用了不支持的 HLS 功能")
    return None


def check_manifest_track_path(target: str, expected: dict[str, str]):
    """A video rendition or segment must retain Jellyfin's negotiated selection."""
    parsed = urlsplit(target)
    if "/subtitles/" in parsed.path.casefold() or not expected:
        return
    fields = {}
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        key = key.casefold()
        if key in expected or key == "params":
            if key in fields or key == "params":
                raise HTTPException(502, "HLS 资源未保留所选轨道")
            fields[key] = value
    if fields != expected:
        raise HTTPException(502, "HLS 资源未保留所选轨道")


def rewrite_manifest(body: str, session: dict, parent: str) -> str:
    assets = {}
    lines = body.splitlines()
    if not lines or lines[0] != "#EXTM3U":
        raise HTTPException(502, "媒体服务返回无效的 HLS 清单")

    upstream = urlsplit(session.get("upstream_path", ""))
    track_fields = {key.casefold(): value for key, value in parse_qsl(upstream.query)}
    hide_subtitles = (
        track_fields.get("subtitlestreamindex") == "-1"
        or track_fields.get("subtitlemethod", "").casefold() == "encode"
    )
    expected = {
        key: track_fields[key]
        for key in (
            "mediasourceid",
            "audiostreamindex",
            "subtitlestreamindex",
            "subtitlemethod",
        )
        if key in track_fields
    }

    def replace(uri: str) -> str:
        target = upstream_url(session["item_id"], uri, parent=parent)
        check_manifest_track_path(target, expected)
        token = hashlib.sha256(target.encode()).hexdigest()
        assets[token] = target
        return f'{session_path(session["id"])}/assets/{token}'

    rewritten = ["#EXTM3U"]
    rendition = 0
    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        if not line.startswith("#"):
            rewritten.append(replace(line))
            continue
        if line.startswith("#EXT-X-MEDIA:"):
            rendition += 1
        if output := manifest_tag(
            line, replace, rendition, hide_subtitles=hide_subtitles
        ):
            rewritten.append(output)

    with closing(connect(database_path())) as con, con:
        con.executemany(
            """INSERT OR IGNORE INTO playback_assets(session_id,id,upstream_path)
               SELECT id, ?, ? FROM playback_sessions WHERE id=? AND revoked_at IS NULL""",
            [(token, target, session["id"]) for token, target in assets.items()],
        )
    return "\n".join(rewritten) + "\n"
