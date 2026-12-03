import asyncio
import os
from unittest.mock import AsyncMock

os.environ["CINEMA_TOKEN"] = "test-token-for-family-cinema-123456"
from fastapi.testclient import TestClient
from fastapi import HTTPException
from backend.app.routers import legacy as main

client = TestClient(main.app)
AUTH = {"Authorization": "Bearer " + os.environ["CINEMA_TOKEN"]}


def test_auth_and_validation():
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/requests").status_code == 401
    assert client.get("/api/search?q=x&kind=invalid", headers=AUTH).status_code == 422
    assert (
        client.post(
            "/api/requests", headers=AUTH, json={"kind": "tv", "external_id": -1}
        ).status_code
        == 422
    )


def test_unconfigured_does_not_fabricate_results(monkeypatch):
    monkeypatch.delenv("SONARR_URL", raising=False)
    response = client.get("/api/search?q=test&kind=tv", headers=AUTH)
    assert response.status_code == 503
    assert "尚未配置" in response.json()["detail"]


def test_search_normalizes_and_does_not_leak_keys(monkeypatch):
    monkeypatch.setattr(
        main,
        "call",
        AsyncMock(
            return_value=[
                {
                    "tvdbId": 12,
                    "title": "Test",
                    "year": 2020,
                    "apiKey": "secret",
                    "id": 3,
                }
            ]
        ),
    )
    result = client.get("/api/search?q=test&kind=tv", headers=AUTH).json()
    assert result[0]["id"] == 12 and result[0]["existing"]
    assert "secret" not in str(result)


def test_submit_reconciles_retry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA", tmp_path)
    stored = []
    writes = []

    async def upstream(name, path, method="GET", payload=None, params=None):
        if path.endswith("/qualityprofile"):
            return [{"id": 1, "name": "HD"}]
        if path.endswith("/rootfolder"):
            return [{"path": "/data/media/tv"}]
        if path.endswith("/lookup"):
            return [
                {
                    "tvdbId": 12,
                    "title": "Test",
                    "seasons": [{"seasonNumber": 0}, {"seasonNumber": 1}],
                }
            ]
        if method == "POST":
            writes.append(payload)
            stored.append(payload)
            return payload
        return stored

    monkeypatch.setattr(main, "call", upstream)
    body = main.Request(
        kind="tv", external_id=12, quality_profile_id=1, root_folder="/data/media/tv"
    )

    # Same event loop, as used by the single-worker server.
    async def submit_twice():
        return await asyncio.gather(main.request_title(body), main.request_title(body))

    result = asyncio.run(submit_twice())
    assert [x["state"] for x in result] == ["monitoring", "existing"]
    assert len(writes) == 1
    assert writes[0]["seasons"][0]["monitored"] is False
    assert writes[0]["seasons"][1]["monitored"] is True
    assert len(client.get("/api/requests", headers=AUTH).json()) == 1


def test_upstream_error_is_not_recorded_as_success(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "call", AsyncMock(side_effect=HTTPException(504, "超时")))
    result = client.post(
        "/api/requests",
        headers=AUTH,
        json={
            "kind": "movie",
            "external_id": 5,
            "quality_profile_id": 1,
            "root_folder": "/media",
        },
    )
    assert result.status_code == 504
    assert client.get("/api/requests", headers=AUTH).json() == []


def test_resource_result_redacts_download_credentials(monkeypatch):
    monkeypatch.setattr(
        main,
        "call",
        AsyncMock(
            return_value=[
                {
                    "title": "X",
                    "downloadUrl": "http://site/?apikey=secret",
                    "guid": "secret",
                }
            ]
        ),
    )
    result = client.get("/api/resources?q=x", headers=AUTH)
    assert result.status_code == 200 and "secret" not in result.text


def test_library_requires_user_scope(monkeypatch):
    monkeypatch.delenv("JELLYFIN_USER_ID", raising=False)
    assert client.get("/api/library", headers=AUTH).status_code == 503
