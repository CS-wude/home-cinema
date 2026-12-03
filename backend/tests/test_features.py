import asyncio
import os
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from backend.app.routers import legacy as main
from backend.tests.test_api import client, AUTH
from scripts.cinema import backup, restore, setup


def test_selected_seasons_only_and_future_monitor_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA", tmp_path)
    writes = []

    async def call(name, path, method="GET", payload=None, params=None):
        if path.endswith("/qualityprofile"):
            return [{"id": 1, "name": "HD"}]
        if path.endswith("/rootfolder"):
            return [{"path": "/media"}]
        if path.endswith("/lookup"):
            return [
                {
                    "tvdbId": 2,
                    "title": "T",
                    "seasons": [{"seasonNumber": i} for i in range(3)],
                }
            ]
        if method == "POST":
            writes.append(payload)
            return payload
        return []

    monkeypatch.setattr(main, "call", call)
    body = {
        "kind": "tv",
        "external_id": 2,
        "quality_profile_id": 1,
        "root_folder": "/media",
        "seasons": [2],
        "search_now": False,
    }
    assert client.post("/api/requests", headers=AUTH, json=body).status_code == 200
    assert [x["monitored"] for x in writes[0]["seasons"]] == [False, False, True]
    assert writes[0]["monitorNewItems"] == "none"
    assert writes[0]["addOptions"]["searchForMissingEpisodes"] is False
    body["external_id"] = 3
    body["seasons"] = []
    assert client.post("/api/requests", headers=AUTH, json=body).status_code == 422
    body.update(kind="movie", seasons=[2])
    assert client.post("/api/requests", headers=AUTH, json=body).status_code == 422


@pytest.mark.parametrize(
    "version,action,endpoint",
    [("v5.2.0", "pause", "stop"), ("v4.6.7", "resume", "resume")],
)
def test_download_control_versioned_contract(monkeypatch, version, action, endpoint):
    async def upstream(name, path, *args, **kwargs):
        if path.endswith("/info"):
            return [{"hash": "a" * 40}]
        if path.endswith("/version"):
            return version
        assert path == "/api/v2/torrents/" + endpoint
        assert args == ("POST", {"hashes": "a" * 40})
        return {}

    monkeypatch.setattr(main, "call", upstream)
    assert (
        client.post(
            "/api/downloads/" + "a" * 40 + "/control",
            json={"action": action},
            headers=AUTH,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/downloads/all/control", json={"action": action}, headers=AUTH
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/downloads/" + "a" * 40 + "/control",
            json={"action": "delete"},
            headers=AUTH,
        ).status_code
        == 422
    )


def test_unified_search_retains_local_on_metadata_failure(monkeypatch):
    async def failed(*a, **kw):
        raise HTTPException(504, "元数据超时")

    monkeypatch.setattr(main, "search", failed)
    monkeypatch.setattr(
        main, "library", AsyncMock(return_value=[{"id": "abc", "title": "Local"}])
    )
    data = client.get("/api/discover?q=test&kind=tv", headers=AUTH).json()
    assert data["titles"]["error"] and data["local"]["items"][0]["title"] == "Local"


def test_home_does_not_leak_keys_and_uses_user_scope(monkeypatch):
    monkeypatch.setenv("JELLYFIN_USER_ID", "abc123")
    monkeypatch.setenv("JELLYFIN_PUBLIC_URL", "http://media.local:8096")
    paths = []

    async def upstream(name, path, **kw):
        paths.append(path)
        return {
            "Items": [
                {
                    "Id": "def456",
                    "Name": "Test",
                    "Type": "Episode",
                    "RunTimeTicks": 100,
                    "UserData": {"PlaybackPositionTicks": 25},
                    "Path": "/secret",
                    "apiKey": "SECRET",
                }
            ]
        }

    monkeypatch.setattr(main, "call", upstream)
    response = client.get("/api/home", headers=AUTH)
    assert response.json()["resume"]["items"][0]["progress"] == 0.25
    assert all("/Users/abc123/" in path for path in paths)
    assert "SECRET" not in response.text and "/secret" not in response.text


def test_public_url_rejects_embedded_credentials(monkeypatch):
    monkeypatch.setenv("JELLYFIN_PUBLIC_URL", "http://user:secret@media.local")
    assert main.public_play_url("abc") is None
    monkeypatch.setenv("JELLYFIN_PUBLIC_URL", "javascript:alert(1)")
    assert main.public_play_url("abc") is None


def test_backup_restore_and_tamper_detection(tmp_path):
    source = tmp_path / "source.sqlite"
    with sqlite3.connect(source) as con:
        con.execute("CREATE TABLE example(x)")
        con.execute("INSERT INTO example VALUES(42)")
    backup(source, tmp_path / "backup")
    restore(tmp_path / "backup", tmp_path / "restored")
    with sqlite3.connect(tmp_path / "restored/cinema.sqlite") as con:
        assert con.execute("SELECT x FROM example").fetchone()[0] == 42
    with pytest.raises(ValueError):
        restore(tmp_path / "backup", tmp_path / "restored")
    with (tmp_path / "backup/cinema.sqlite").open("ab") as f:
        f.write(b"corrupted")
    with pytest.raises(ValueError):
        restore(tmp_path / "backup", tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_init_never_overwrites_existing_config(tmp_path):
    destination = tmp_path / ".env"
    setup(destination)
    original = destination.read_text()
    assert "CINEMA_TOKEN=\n" not in original
    with pytest.raises(FileExistsError):
        setup(destination)
    assert destination.read_text() == original


@pytest.mark.parametrize("login_status,login_text", [(200, "Ok."), (204, "")])
def test_qbit_transport_cookie_form_and_empty_response(
    monkeypatch, login_status, login_text
):
    monkeypatch.setenv("QBITTORRENT_URL", "http://qbit.test")
    original = httpx.AsyncClient

    def handler(request):
        if request.url.path.endswith("/login"):
            return httpx.Response(
                login_status,
                text=login_text,
                headers={"set-cookie": "QBT_SID_8080=session; Path=/"},
            )
        assert "QBT_SID_8080=session" in request.headers["cookie"]
        assert request.headers["referer"] == "http://qbit.test/"
        assert request.content == b"hashes=abc"
        return httpx.Response(200)

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )
    assert (
        asyncio.run(
            main.call("qbittorrent", "/api/v2/torrents/stop", "POST", {"hashes": "abc"})
        )
        == {}
    )


def test_existing_registration_needs_no_new_rules(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA", tmp_path)
    upstream = AsyncMock(return_value=[{"tvdbId": 2, "title": "Existing"}])
    monkeypatch.setattr(main, "call", upstream)
    r = client.post(
        "/api/requests", headers=AUTH, json={"kind": "tv", "external_id": 2}
    )
    assert r.status_code == 200 and r.json()["state"] == "existing"
    assert upstream.await_count == 1


def test_selected_season_not_in_metadata_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA", tmp_path)

    async def upstream(name, path, *a, **kw):
        if path.endswith("/series"):
            return []
        if path.endswith("/qualityprofile"):
            return [{"id": 1, "name": "HD"}]
        if path.endswith("/rootfolder"):
            return [{"path": "/media"}]
        if path.endswith("/lookup"):
            return [{"tvdbId": 2, "title": "T", "seasons": [{"seasonNumber": 1}]}]
        raise AssertionError("Must not write")

    monkeypatch.setattr(main, "call", upstream)
    r = client.post(
        "/api/requests",
        headers=AUTH,
        json={
            "kind": "tv",
            "external_id": 2,
            "quality_profile_id": 1,
            "root_folder": "/media",
            "seasons": [99],
        },
    )
    assert r.status_code == 422


def test_readiness_exposes_presence_not_credentials(monkeypatch):
    async def upstream(name, path, **kw):
        if path.endswith("/qualityprofile"):
            return [{"id": 1, "name": "HD"}]
        if path.endswith("/rootfolder"):
            return [{"path": "/secret-path"}]
        if path.endswith("/downloadclient"):
            return [{"enable": True, "password": "secret-password"}]
        if path.endswith("/indexer"):
            return []

    monkeypatch.setattr(main, "call", upstream)
    r = client.get("/api/readiness", headers=AUTH)
    assert (
        r.status_code == 200
        and "/secret-path" not in r.text
        and "secret-password" not in r.text
    )
    assert r.json()["engines"][0]["checks"][-1]["ready"] is False


def test_acceptance_never_equates_configuration_to_complete_chain():
    from scripts.acceptance import evaluate_readiness

    assert not evaluate_readiness({"engines": []})
    assert not evaluate_readiness({"engines": [{"checks": [], "error": None}]})
    assert evaluate_readiness(
        {"engines": [{"checks": [{"ready": True}], "error": None}]}
    )


def test_library_pagination_is_forwarded_and_validated(monkeypatch):
    monkeypatch.setenv("JELLYFIN_USER_ID", "abc123")
    upstream = AsyncMock(return_value={"Items": []})
    monkeypatch.setattr(main, "call", upstream)
    assert client.get("/api/library?page=2", headers=AUTH).status_code == 200
    assert upstream.call_args.kwargs["params"]["StartIndex"] == 60
    assert client.get("/api/library?page=0", headers=AUTH).status_code == 422
