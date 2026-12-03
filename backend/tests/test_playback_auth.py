from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.app import playback
from backend.app.auth import Principal
from backend.app.db import connect, migrate_database

ITEM = "a" * 32
USER = "b" * 32
OTHER = "c" * 32
ACTOR = Principal("member", "child", 1, "UTC", USER)
BASE = "https://media.example/jellyfin"
USER_DTO = {"Id": USER, "Policy": {"IsDisabled": False, "EnableMediaPlayback": True}}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    path = tmp_path / "db.sqlite"
    migrate_database(path)
    with closing(connect(path)) as con, con:
        con.execute(
            "INSERT INTO members(id,username,password_hash,role,jellyfin_user_id) VALUES(?,?,?,?,?)",
            ("member", "member", "unused", ACTOR.role, USER),
        )
    monkeypatch.setattr(playback, "database_path", lambda: path)
    monkeypatch.setattr(playback.components, "config", lambda _: BASE)
    monkeypatch.setattr(playback.components, "setting", lambda *_: "PRIVATE")
    return path


def mock_entitlement(monkeypatch, items, policy=USER_DTO):
    async def call(service, path, **kwargs):
        assert service == "jellyfin"
        if path == f"/Users/{USER}":
            return policy
        assert kwargs["params"]["userId"] == USER
        assert path == f"/Items/{ITEM}"
        return items[0] if items else {}

    monkeypatch.setattr(playback.components, "call", call)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"Id": OTHER, "Type": "Movie", "OfficialRating": "G"}],
        [{"Id": ITEM, "Type": "Movie"}],
    ],
)
async def test_child_access_denied(repo, monkeypatch, items):
    mock_entitlement(monkeypatch, items)
    with pytest.raises(HTTPException) as exc:
        await playback.entitled_item(ACTOR, ITEM)
    assert exc.value.status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize(
    "reason", ["revoked", "expired", "changed_policy", "other_member"]
)
async def test_revoked_session_cannot_fetch_next_segment(repo, monkeypatch, reason):
    mock_entitlement(
        monkeypatch, [{"Id": ITEM, "Type": "Movie", "OfficialRating": "G"}]
    )
    now = datetime.now(UTC)
    expires = now + timedelta(hours=-1 if reason == "expired" else 1)
    actor = {
        "changed_policy": Principal("member", "child", 2, "UTC", USER),
        "other_member": Principal("other", "child", 1, "UTC", USER),
    }.get(reason, ACTOR)
    with closing(connect(repo)) as con, con:
        con.execute(
            """INSERT INTO playback_sessions(id,user_id,item_id,device_id,created_at,expires_at,
                 policy_revision,revoked_at,mode,upstream_path,jellyfin_user_id,play_session_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "session",
                ACTOR.user_id,
                ITEM,
                "device",
                now.isoformat(),
                expires.isoformat(),
                1,
                now.isoformat() if reason == "revoked" else None,
                "hls",
                f"/Videos/{ITEM}/master.m3u8",
                USER,
                "play",
            ),
        )
    with pytest.raises(HTTPException):
        await playback.get_authorized_session("session", actor)


@pytest.mark.parametrize(
    "reference",
    [
        "https://bad.example/x",
        "//media.example/x",
        f"/jellyfin/Videos/{OTHER}/stream",
        f"/Videos/{ITEM}/%252e%252e/Sessions",
        "file:///tmp/stream",
        f"/Videos/{ITEM}/../../Users",
    ],
)
def test_upstream_references_are_scoped(repo, reference):
    with pytest.raises(HTTPException):
        playback.upstream_url(ITEM, reference)


@pytest.mark.anyio
async def test_proxy_rewrites_hls_preserves_range_and_closes(repo, monkeypatch):
    from backend.app.routers import playback as routes

    closed = []

    class Tracked(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"bytes"

        async def aclose(self):
            closed.append(True)

    async def transport(request):
        assert request.headers["X-Emby-Token"] == "PRIVATE"
        if request.url.path.endswith("master.m3u8"):
            return httpx.Response(
                200,
                text='#EXTM3U\n#EXT-X-MAP:URI="hls1/main/0.mp4"\nhls1/main/1.ts?api_key=PRIVATE\n',
            )
        assert request.headers["Range"] == "bytes=0-4"
        return httpx.Response(
            206,
            headers={
                "Content-Type": "video/mp2t",
                "Accept-Ranges": "bytes",
                "Content-Range": "bytes 0-4/10",
            },
            stream=Tracked(),
        )

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(transport), headers={"X-Emby-Token": "PRIVATE"}
    )
    monkeypatch.setattr(routes, "stream_client", lambda: client)
    now = datetime.now(UTC).isoformat()
    with closing(connect(repo)) as con, con:
        con.execute(
            """INSERT INTO playback_sessions(id,user_id,item_id,device_id,created_at,expires_at,
                 policy_revision,revoked_at,mode,upstream_path,jellyfin_user_id,play_session_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "session",
                ACTOR.user_id,
                ITEM,
                "device",
                now,
                now,
                1,
                None,
                "hls",
                "",
                USER,
                "play",
            ),
        )
    row = {"id": "session", "item_id": ITEM}
    request = Request({"type": "http", "method": "GET", "headers": []})
    manifest = await routes.proxy(request, row, f"/Videos/{ITEM}/master.m3u8")
    assert b"PRIVATE" not in manifest.body
    assert manifest.body.count(b"/api/v1/playback/session/assets/") == 2
    assert client.is_closed

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(transport), headers={"X-Emby-Token": "PRIVATE"}
    )
    request = Request(
        {"type": "http", "method": "GET", "headers": [(b"range", b"bytes=0-4")]}
    )
    segment = await routes.proxy(request, row, f"/Videos/{ITEM}/hls1/main/1.ts")
    assert segment.status_code == 206
    assert segment.headers["content-range"] == "bytes 0-4/10"
    assert [chunk async for chunk in segment.body_iterator] == [b"bytes"]
    assert client.is_closed and closed == [True]


@pytest.mark.anyio
async def test_redirect_is_never_followed(repo, monkeypatch):
    from backend.app.routers import playback as routes

    calls = []

    async def transport(request):
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://bad.example/secret"})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(transport), headers={"X-Emby-Token": "PRIVATE"}
    )
    monkeypatch.setattr(routes, "stream_client", lambda: client)
    request = Request({"type": "http", "method": "GET", "headers": []})
    with pytest.raises(HTTPException) as exc:
        await routes.proxy(
            request, {"id": "session", "item_id": ITEM}, f"/Videos/{ITEM}/stream"
        )
    assert exc.value.status_code == 502
    assert len(calls) == 1 and client.is_closed


@pytest.mark.anyio
async def test_selected_index_validated_before_negotiation(repo, monkeypatch):
    requests = []

    async def call(_, path, **kwargs):
        payload = kwargs.get("payload", {}).copy()
        requests.append((path, kwargs | {"payload": payload}))
        if path == f"/Users/{USER}":
            return USER_DTO
        if path == f"/Items/{ITEM}":
            return {"Id": ITEM, "Type": "Movie", "OfficialRating": "G"}
        return {
            "PlaySessionId": "server-play-id",
            "MediaSources": [
                {
                    "Id": ITEM,
                    "Protocol": "File",
                    "SupportsDirectPlay": True,
                    "SupportsTranscoding": True,
                    "DefaultAudioStreamIndex": payload.get("AudioStreamIndex", 2),
                    "TranscodingUrl": (
                        f"/Videos/{ITEM}/master.m3u8?api_key=PRIVATE&MediaSourceId={ITEM}"
                        f"&AudioStreamIndex={payload.get('AudioStreamIndex', 2)}"
                    ),
                    "MediaStreams": [
                        {"Type": "Audio", "Index": 2, "Path": "/internal/path"}
                    ],
                }
            ],
        }

    monkeypatch.setattr(playback.components, "call", call)
    with pytest.raises(HTTPException) as exc:
        await playback.start_playback(
            ACTOR,
            playback.PlaybackStart(
                item_id=ITEM,
                device_id="device",
                audio_index=123,
            ),
        )
    assert exc.value.status_code == 422
    assert "AudioStreamIndex" not in requests[-1][1]["payload"]
    session = await playback.start_playback(
        ACTOR,
        playback.PlaybackStart(
            item_id=ITEM,
            device_id="device",
            audio_index=2,
            start_ticks=50_000_000,
        ),
    )
    assert session.mode == "hls"
    assert requests[-1][1]["payload"]["AudioStreamIndex"] == 2
    assert session.position_ticks == 50_000_000
    assert "PRIVATE" not in session.model_dump_json()
    assert "/internal/path" not in session.model_dump_json()
    current = await playback.get_authorized_session(session.id, ACTOR)
    assert "PRIVATE" not in current["upstream_path"]

    direct = await playback.start_playback(
        ACTOR,
        playback.PlaybackStart(
            item_id=ITEM,
            device_id="device",
        ),
    )
    assert direct.mode == "direct"
    playback.revoke_session(session.id, ACTOR)
    with pytest.raises(HTTPException):
        await playback.get_authorized_session(session.id, ACTOR)


@pytest.mark.anyio
async def test_cancelled_stream_closes_upstream_and_client(repo, monkeypatch):
    import anyio
    from backend.app.routers import playback as routes

    entered = anyio.Event()
    closed = []

    class Tracked(httpx.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            await anyio.sleep_forever()
            yield b"unreachable"

        async def aclose(self):
            await anyio.sleep(0)
            closed.append(True)

    async def transport(request):
        return httpx.Response(
            200, headers={"Content-Type": "video/mp4"}, stream=Tracked()
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(transport))
    monkeypatch.setattr(routes, "stream_client", lambda: client)
    request = Request({"type": "http", "method": "GET", "headers": []})
    response = await routes.proxy(
        request, {"id": "session", "item_id": ITEM}, f"/Videos/{ITEM}/stream"
    )

    async def consume():
        async for _ in response.body_iterator:
            pass

    async with anyio.create_task_group() as work:
        work.start_soon(consume)
        await entered.wait()
        work.cancel_scope.cancel()
    assert closed == [True]
    assert client.is_closed


@pytest.mark.parametrize("selected_vtt", [False, True])
def test_playback_http_rechecks_entitlement_and_auth_session(
    repo, monkeypatch, selected_vtt
):
    import time

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.app.auth import AuthStore, token_hash
    from backend.app.routers import auth
    from backend.app.routers import playback as routes

    with closing(connect(repo)) as con, con:
        con.execute(
            """INSERT INTO sessions(id,user_id,device_id,token_hash,expires_at,policy_revision,mode)
               VALUES(?,?,?,?,?,?,?)""",
            (
                "login",
                ACTOR.user_id,
                "device",
                token_hash("test-token"),
                time.time() + 3600,
                1,
                "device",
            ),
        )
    monkeypatch.setattr(auth, "store", lambda: AuthStore(repo))
    entitled = True

    async def call(_, path, **kwargs):
        if path == f"/Users/{USER}":
            return USER_DTO
        if path == f"/Items/{ITEM}":
            if not entitled:
                raise HTTPException(404)
            return {"Id": ITEM, "Type": "Movie", "OfficialRating": "G"}
        payload = kwargs["payload"]
        fields = {}
        query = "api_key=PRIVATE"
        if payload.get("SubtitleStreamIndex") == 3:
            subtitle_profiles = payload["DeviceProfile"]["SubtitleProfiles"]
            assert {"Format": "vtt", "Method": "Encode"} in subtitle_profiles
            method = (
                "Encode"
                if payload.get("AlwaysBurnInSubtitleWhenTranscoding")
                else "Hls"
            )
            query += (
                f"&MediaSourceId={ITEM}&SubtitleStreamIndex=3&SubtitleMethod={method}"
            )
            fields["DefaultSubtitleStreamIndex"] = 3
        return {
            "PlaySessionId": "server-play-id",
            "MediaSources": [
                {
                    "Id": ITEM,
                    "SupportsTranscoding": True,
                    "TranscodingUrl": f"/Videos/{ITEM}/master.m3u8?{query}",
                    "MediaStreams": [{"Type": "Subtitle", "Index": 3, "Codec": "vtt"}],
                    **fields,
                }
            ],
        }

    async def transport(request):
        assert request.url.host == "media.example"
        path = "hls1/main/1.ts"
        if selected_vtt:
            assert request.url.params["SubtitleMethod"] == "Encode"
            assert request.url.params["SubtitleStreamIndex"] == "3"
            path += "?" + request.url.query.decode()
        return httpx.Response(200, text=f"#EXTM3U\n#EXTINF:3,\n{path}\n")

    monkeypatch.setattr(playback.components, "call", call)
    monkeypatch.setattr(
        routes,
        "stream_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(transport)),
    )
    app = FastAPI()
    app.include_router(routes.router)
    prefix = "/api/v1/playback"
    bearer = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        body = {"item_id": ITEM, "device_id": "device"}
        if selected_vtt:
            body["subtitle_index"] = 3
        response = client.post(prefix + "/sessions", headers=bearer, json=body)
        assert response.status_code == 201, response.text
        session = response.json()
        manifest_path = session["manifest_path"]
        assert client.get(manifest_path).status_code == 401
        manifest = client.get(manifest_path, headers=bearer)
        assert manifest.status_code == 200
        asset = next(
            line for line in manifest.text.splitlines() if line.startswith(prefix)
        )
        entitled = False
        assert client.get(asset, headers=bearer).status_code == 403
        entitled = True
        assert (
            client.delete(
                prefix + "/sessions/" + session["id"], headers=bearer
            ).status_code
            == 204
        )
        assert client.get(asset, headers=bearer).status_code == 403
        with closing(connect(repo)) as con, con:
            con.execute("UPDATE sessions SET revoked=1 WHERE id='login'")
        assert client.get(asset, headers=bearer).status_code == 401


@pytest.mark.anyio
@pytest.mark.parametrize(
    "policy",
    [
        {},
        {"IsDisabled": True, "EnableMediaPlayback": True},
        {"IsDisabled": False, "EnableMediaPlayback": False},
    ],
)
async def test_disabled_jellyfin_playback_is_denied(repo, monkeypatch, policy):
    mock_entitlement(
        monkeypatch,
        [{"Id": ITEM, "Type": "Movie", "OfficialRating": "G"}],
        {"Id": USER, "Policy": policy},
    )
    with pytest.raises(HTTPException) as exc:
        await playback.entitled_item(ACTOR, ITEM)
    assert exc.value.status_code == 403


def test_manifest_drops_untrusted_metadata_and_preserves_playback(repo):
    session = {"id": "session", "item_id": ITEM}
    parent = f"{BASE}/Videos/{ITEM}/master.m3u8"
    manifest = playback.rewrite_manifest(
        "#EXTM3U\n"
        '#EXT-X-SESSION-DATA:DATA-ID="metadata",VALUE="https://upstream.invalid/?token=PRIVATE"\n'
        "#EXT-X-UNRECOGNIZED:https://upstream.invalid/PRIVATE\n"
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="https://upstream.invalid/PRIVATE",'
        'NAME="PRIVATE",DEFAULT=YES,FORCED=NO,URI="abc/Subtitles/2/subtitles.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=3000,SUBTITLES="https://upstream.invalid/PRIVATE",X-PATH="PRIVATE"\n'
        "main.m3u8\n"
        "#EXTINF:3.25,https://upstream.invalid/PRIVATE\n"
        "hls1/main/1.ts\n",
        session,
        parent,
    )
    assert "upstream.invalid" not in manifest and "PRIVATE" not in manifest
    assert (
        "#EXT-X-SESSION-DATA" not in manifest and "#EXT-X-UNRECOGNIZED" not in manifest
    )
    assert "#EXTINF:3.25,\n" in manifest
    assert manifest.count("/api/v1/playback/session/assets/") == 3
    group = next(
        line for line in manifest.splitlines() if line.startswith("#EXT-X-MEDIA:")
    )
    variant = next(
        line for line in manifest.splitlines() if line.startswith("#EXT-X-STREAM-INF:")
    )
    assert (
        group.split('GROUP-ID="')[1].split('"')[0]
        == variant.split('SUBTITLES="')[1].split('"')[0]
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "audio_index, subtitle_index, defaults, query",
    [
        (2, None, {"DefaultAudioStreamIndex": 1}, "AudioStreamIndex=2"),
        (2, None, {"DefaultAudioStreamIndex": 2}, "AudioStreamIndex=1"),
        (2, None, {"DefaultAudioStreamIndex": 2}, ""),
        (
            None,
            3,
            {"DefaultSubtitleStreamIndex": 4},
            "SubtitleStreamIndex=3&SubtitleMethod=Encode",
        ),
        (
            None,
            3,
            {"DefaultSubtitleStreamIndex": 3},
            "SubtitleStreamIndex=3&SubtitleMethod=External",
        ),
        (
            None,
            3,
            {"DefaultSubtitleStreamIndex": 3},
            "SubtitleStreamIndex=3&SubtitleMethod=Encode&MediaSourceId=other",
        ),
        (None, -1, {"DefaultSubtitleStreamIndex": 3}, ""),
        (
            None,
            -1,
            {"DefaultSubtitleStreamIndex": -1},
            "SubtitleStreamIndex=3&SubtitleMethod=Encode",
        ),
    ],
)
async def test_unverified_track_negotiation_is_rejected(
    repo, monkeypatch, audio_index, subtitle_index, defaults, query
):
    async def call(_, path, **kwargs):
        if path == f"/Users/{USER}":
            return USER_DTO
        if path == f"/Items/{ITEM}":
            return {"Id": ITEM, "Type": "Movie", "OfficialRating": "G"}
        return {
            "MediaSources": [
                {
                    "Id": ITEM,
                    "SupportsTranscoding": True,
                    "TranscodingUrl": f"/Videos/{ITEM}/master.m3u8?MediaSourceId={ITEM}&{query}",
                    "MediaStreams": [
                        {"Type": "Audio", "Index": 2},
                        {"Type": "Subtitle", "Index": 3},
                    ],
                    **defaults,
                }
            ]
        }

    monkeypatch.setattr(playback.components, "call", call)
    with pytest.raises(HTTPException) as exc:
        await playback.start_playback(
            ACTOR,
            playback.PlaybackStart(
                item_id=ITEM,
                device_id="device",
                audio_index=audio_index,
                subtitle_index=subtitle_index,
            ),
        )
    assert exc.value.status_code == 409
    with closing(connect(repo)) as con:
        assert con.execute("SELECT COUNT(*) FROM playback_sessions").fetchone()[0] == 0


@pytest.mark.parametrize(
    "index, fields", [(3, "&SubtitleStreamIndex=3&SubtitleMethod=Encode"), (-1, "")]
)
def test_verified_subtitle_delivery_hides_alternate_renditions(repo, index, fields):
    upstream = playback.verified_track_url(
        f"{BASE}/Videos/{ITEM}/master.m3u8?MediaSourceId={ITEM}{fields}",
        {"Id": ITEM, "DefaultSubtitleStreamIndex": index},
        playback.PlaybackStart(item_id=ITEM, device_id="device", subtitle_index=index),
    )
    assert f"SubtitleStreamIndex={index}" in upstream
    query = httpx.URL(upstream).query.decode()
    manifest = playback.rewrite_manifest(
        "#EXTM3U\n"
        '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="sub",DEFAULT=YES,'
        'URI="abc/Subtitles/4/subtitles.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=3000,SUBTITLES="subs"\n'
        f"main.m3u8?{query}\n",
        {"id": "session", "item_id": ITEM, "upstream_path": upstream},
        upstream,
    )
    assert "#EXT-X-MEDIA" not in manifest and "SUBTITLES=" not in manifest
    assert manifest.count("/api/v1/playback/session/assets/") == 1


def test_manifest_rejects_rendition_that_switches_negotiated_stream(repo):
    parent = f"{BASE}/Videos/{ITEM}/master.m3u8?MediaSourceId={ITEM}&AudioStreamIndex=2"
    with pytest.raises(HTTPException) as exc:
        playback.rewrite_manifest(
            "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=3000\n"
            f"main.m3u8?MediaSourceId={ITEM}&AudioStreamIndex=1\n",
            {"id": "session", "item_id": ITEM, "upstream_path": parent},
            parent,
        )
    assert exc.value.status_code == 502


@pytest.mark.anyio
async def test_explicit_version_selection(repo, monkeypatch):
    async def call(_, path, **kwargs):
        if path == f"/Users/{USER}":
            return USER_DTO
        if path == f"/Items/{ITEM}":
            return {"Id": ITEM, "Type": "Movie", "OfficialRating": "G"}
        return {
            "MediaSources": [
                {"Id": version, "Protocol": "File", "SupportsDirectPlay": True}
                for version in (ITEM, OTHER)
            ]
        }

    monkeypatch.setattr(playback.components, "call", call)

    def body(version):
        return playback.PlaybackStart(
            item_id=ITEM, device_id="phone", media_source_id=version
        )

    assert (await playback.start_playback(ACTOR, body(OTHER))).media_source_id == OTHER
    with pytest.raises(HTTPException) as exc:
        await playback.start_playback(ACTOR, body("absent"))
    assert exc.value.status_code == 409
