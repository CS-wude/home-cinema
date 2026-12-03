"""Application contract workflow using an isolated upstream, not real-media acceptance."""

from backend.app.routers import legacy as main
from backend.tests import ui_fixture
from backend.tests.test_api import client, AUTH


def test_code_workflow_search_subscribe_control_library(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "call", ui_fixture.upstream)
    monkeypatch.setattr(ui_fixture, "added", [])
    monkeypatch.setattr(ui_fixture, "paused", False)
    monkeypatch.setenv("JELLYFIN_USER_ID", "abc123")
    monkeypatch.setenv("JELLYFIN_PUBLIC_URL", "http://media.test")
    found = client.get("/api/discover?q=test&kind=tv", headers=AUTH).json()
    assert found["titles"]["items"][0]["id"] == 22
    assert found["local"]["items"][0]["id"] == "def456"
    details = client.get("/api/titles/tv/22", headers=AUTH).json()
    assert len(details["seasons"]) == 3
    response = client.post(
        "/api/requests",
        headers=AUTH,
        json={
            "kind": "tv",
            "external_id": 22,
            "quality_profile_id": 1,
            "root_folder": "/data/media/tv",
            "seasons": [2],
        },
    )
    assert response.status_code == 200
    assert ui_fixture.added[0]["seasons"][1]["monitored"] is False
    assert ui_fixture.added[0]["seasons"][2]["monitored"] is True
    assert client.get("/api/tracking", headers=AUTH).json()[0]["state"] == "monitoring"
    # Re-registration must not create a second upstream title.
    assert (
        client.post(
            "/api/requests", headers=AUTH, json={"kind": "tv", "external_id": 22}
        ).json()["state"]
        == "existing"
    )
    assert len(ui_fixture.added) == 1
    control = "/api/downloads/" + "a" * 40 + "/control"
    assert (
        client.post(control, headers=AUTH, json={"action": "pause"}).status_code == 200
    )
    assert client.get("/api/downloads", headers=AUTH).json()[0]["state"] == "stoppedDL"
    assert (
        client.post(control, headers=AUTH, json={"action": "resume"}).status_code == 200
    )
    assert (
        client.get("/api/downloads", headers=AUTH).json()[0]["state"] == "downloading"
    )
    assert (
        client.get("/api/home", headers=AUTH).json()["resume"]["items"][0]["progress"]
        == 0.25
    )
    assert (
        client.get("/api/library/def456/episodes", headers=AUTH)
        .json()[0]["url"]
        .endswith("id=fed321")
    )
    ready = client.get("/api/readiness", headers=AUTH)
    assert ready.status_code == 200
    assert all(
        c["ready"] for engine in ready.json()["engines"] for c in engine["checks"]
    )
    assert (
        client.get("/api/resources?q=test", headers=AUTH).json()[0]["indexer"]
        == "隔离测试来源"
    )
