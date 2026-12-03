"""Full application chain with generated media and isolated upstream transports."""

from fastapi.testclient import TestClient
from backend.tests.product_fixture import ProductFixture, PASSWORD, MOVIE
from backend.app.main import create_app
from backend.app.offline import OfflineStore


def test_member_request_approval_worker_play_progress_offline_revoke(
    tmp_path, monkeypatch
):
    f = ProductFixture(tmp_path)
    f.install(monkeypatch)
    with TestClient(create_app(f.settings)) as c:

        def login(name, device):
            response = c.post(
                "/api/v1/auth/login",
                json={
                    "username": name,
                    "password": PASSWORD,
                    "mode": "device",
                    "device_id": device,
                },
            )
            assert response.status_code == 200, response.text
            return {"Authorization": "Bearer " + response.json()["access_token"]}

        owner = login("fixture-owner", "owner")
        member = login("fixture-member", "phone")
        child = login("fixture-child", "child")
        search = c.get("/api/v1/family/search?q=fixture&kind=tv", headers=member)
        assert search.status_code == 200
        request = c.post(
            "/api/v1/family/requests",
            headers=member,
            json={
                "media_key": {"kind": "tv", "provider": "tvdb", "external_id": "22"},
                "scope": {"mode": "seasons", "seasons": [1]},
            },
        ).json()
        assert request["status"] == "pending"
        assert (
            c.post(
                f"/api/v1/family/requests/{request['id']}/approve",
                headers=child,
                json={"revision": 1},
            ).status_code
            == 403
        )
        approval = c.post(
            f"/api/v1/family/requests/{request['id']}/approve",
            headers=owner,
            json={"revision": 1},
        )
        assert approval.status_code == 200, approval.text
        f.drain()
        assert f.store.get(approval.json()["id"])["state"] == "succeeded"
        assert [
            x["body"]["episodeIds"] for x in f.commands if x["name"] == "EpisodeSearch"
        ] == [[1]]
        start = c.post(
            "/api/v1/playback/sessions",
            headers=member,
            json={"item_id": MOVIE, "device_id": "phone", "start_ticks": 20000000},
        )
        assert start.status_code == 201, start.text
        session = start.json()
        stream = c.get(
            session["manifest_path"], headers={**member, "Range": "bytes=0-63"}
        )
        assert stream.status_code == 206 and len(stream.content) == 64
        progress = c.post(
            "/api/v1/progress",
            headers=member,
            json={
                "item_id": MOVIE,
                "session_id": session["id"],
                "device_id": "phone",
                "sequence": 1,
                "position_ticks": 20000000,
                "duration_ticks": 120000000,
            },
        )
        assert progress.status_code == 200, progress.text
        assert c.get("/api/v1/me/progress", headers=owner).json() == []
        assert (
            c.get("/api/v1/family/home", headers=member).json()["resume"]["items"][0][
                "id"
            ]
            == MOVIE
        )
        grant = c.post(
            "/api/v1/offline/grants",
            headers=member,
            json={"item_id": MOVIE, "device_id": "phone"},
        )
        assert grant.status_code == 201, grant.text
        f.drain()
        ready = c.get(
            "/api/v1/offline/grants/" + grant.json()["id"], headers=member
        ).json()
        assert ready["state"] == "ready", ready
        download = c.get(
            ready["download_path"], headers={**member, "Range": "bytes=0-127"}
        )
        assert (
            download.status_code == 206
            and download.content == f.media.read_bytes()[:128]
        )
        assert c.get(ready["download_path"], headers=owner).status_code == 403
        assert (
            c.delete(
                "/api/v1/offline/grants/" + ready["id"], headers=member
            ).status_code
            == 204
        )
        assert c.get(ready["download_path"], headers=member).status_code == 403
        assert c.post("/api/v1/auth/logout", headers=member).status_code == 200
        assert c.get(session["manifest_path"], headers=member).status_code == 401
