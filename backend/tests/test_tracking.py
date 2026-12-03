import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from backend.app.routers import legacy as main
from backend.app.tracking import episode_status, queue_status
from backend.tests.test_api import client, AUTH

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "episode,queue,error,expected",
    [
        ({"hasFile": True}, [], "连接失败", "on_disk"),
        (
            {"monitored": True, "airDateUtc": "2025-01-01T00:00:00Z"},
            [],
            None,
            "missing",
        ),
        (
            {"monitored": True, "airDateUtc": "2027-01-01T00:00:00Z"},
            [],
            None,
            "upcoming",
        ),
        ({"monitored": False}, [], None, "unmonitored"),
        ({"monitored": True}, [], None, "unknown"),
        ({"monitored": True, "airDateUtc": "invalid"}, [], None, "unknown"),
        (
            {"monitored": True, "airDateUtc": "2025-01-01T00:00:00Z"},
            [],
            "队列超时",
            "unknown",
        ),
        ({"monitored": True}, [{"status": "downloading"}], None, "downloading"),
        (
            {"hasFile": True},
            [{"trackedDownloadState": "importBlocked"}],
            None,
            "on_disk",
        ),
    ],
)
def test_episode_evidence_precedence(episode, queue, error, expected):
    assert episode_status(episode, queue, error, now=NOW)["state"] == expected


@pytest.mark.parametrize(
    "queue,expected",
    [
        ({"trackedDownloadState": "importBlocked"}, "attention"),
        ({"trackedDownloadState": "failedPending"}, "attention"),
        ({"status": "completed"}, "importing"),
        ({"status": "downloading", "trackedDownloadStatus": "warning"}, "attention"),
        ({"status": "paused"}, "paused"),
        ({"status": "queued"}, "queued"),
        ({"status": "new-future-status"}, "unknown"),
    ],
)
def test_queue_states(queue, expected):
    assert queue_status(queue)["state"] == expected


def seed(monkeypatch, tmp_path, rows):
    monkeypatch.setattr(main, "DATA", tmp_path)
    with main.db() as con:
        con.executemany(
            "INSERT INTO requests(kind,external_id,title,state) VALUES(?,?,?,?)", rows
        )


def test_paginated_queue_and_progress(monkeypatch):
    calls = []

    async def upstream(name, path, **kwargs):
        if path.endswith("/series"):
            return []
        page = kwargs["params"]["page"]
        calls.append(page)
        return {
            "totalRecords": 101,
            "records": [{"status": "downloading", "size": 100, "sizeleft": 25}]
            * (100 if page == 1 else 1),
        }

    monkeypatch.setattr(main, "call", upstream)
    snapshot = asyncio.run(main.engine_snapshot("tv"))
    assert calls == [1, 2] and len(snapshot["queue"]) == 101
    assert queue_status(snapshot["queue"][0])["progress"] == 0.75


def test_partial_engine_failure_and_upgrade_visibility(monkeypatch, tmp_path):
    seed(
        monkeypatch,
        tmp_path,
        [("tv", 12, "Show", "monitoring"), ("movie", 13, "Film", "monitoring")],
    )

    async def upstream(name, path, **kwargs):
        if name == "sonarr":
            raise HTTPException(504, "剧集引擎响应超时")
        if path.endswith("/movie"):
            return [{"id": 2, "tmdbId": 13, "hasFile": True}]
        return {
            "records": [
                {"movieId": 2, "status": "downloading", "size": 100, "sizeleft": 80}
            ],
            "totalRecords": 1,
        }

    monkeypatch.setattr(main, "call", upstream)
    response = client.get("/api/tracking", headers=AUTH)
    assert response.status_code == 200
    data = {x["kind"]: x for x in response.json()}
    assert data["tv"]["state"] == "unknown"
    assert data["movie"]["state"] == "downloading" and data["movie"]["file_count"] == 1


def test_queue_failure_does_not_claim_missing_or_removed(monkeypatch, tmp_path):
    seed(monkeypatch, tmp_path, [("tv", 12, "Show", "monitoring")])

    async def upstream(name, path, **kwargs):
        if path.endswith("/series"):
            return [{"id": 1, "tvdbId": 12, "monitored": True}]
        raise HTTPException(504, "队列超时")

    monkeypatch.setattr(main, "call", upstream)
    data = client.get("/api/tracking", headers=AUTH).json()
    assert data[0]["state"] == "unknown" and data[0]["message"] == "队列超时"


def test_season_pack_is_not_assigned_to_every_episode(monkeypatch, tmp_path):
    seed(monkeypatch, tmp_path, [("tv", 12, "Show", "monitoring")])

    async def upstream(name, path, **kwargs):
        if path.endswith("/series"):
            return [{"id": 1, "tvdbId": 12, "title": "Show"}]
        if path.endswith("/queue"):
            return {
                "totalRecords": 2,
                "records": [
                    {"seriesId": 1, "seasonNumber": 1, "status": "downloading"},
                    {
                        "seriesId": 1,
                        "episodeId": 20,
                        "trackedDownloadState": "importBlocked",
                        "errorMessage": "http://private/?apikey=secret",
                    },
                ],
            }
        return [
            {"id": 20, "seasonNumber": 1, "episodeNumber": 1, "monitored": True},
            {
                "id": 21,
                "seasonNumber": 1,
                "episodeNumber": 2,
                "monitored": True,
                "airDateUtc": "2020-01-01T00:00:00Z",
            },
        ]

    monkeypatch.setattr(main, "call", upstream)
    response = client.get("/api/tracking/tv/12/episodes", headers=AUTH)
    data = response.json()["episodes"]
    assert [x["state"] for x in data] == ["attention", "missing"]
    assert "secret" not in response.text and "http://" not in response.text


def test_unknown_tracking_is_not_proxied(monkeypatch, tmp_path):
    seed(monkeypatch, tmp_path, [])
    call = AsyncMock()
    monkeypatch.setattr(main, "call", call)
    assert client.get("/api/tracking/tv/1/episodes", headers=AUTH).status_code == 404
    call.assert_not_called()
    assert client.get("/api/tracking").status_code == 401


def test_empty_tracking_does_not_need_services(monkeypatch, tmp_path):
    seed(monkeypatch, tmp_path, [])
    call = AsyncMock()
    monkeypatch.setattr(main, "call", call)
    assert client.get("/api/tracking", headers=AUTH).json() == []
    call.assert_not_called()


def test_truncated_queue_is_not_treated_as_complete(monkeypatch):
    async def upstream(name, path, **kwargs):
        if path.endswith("/series"):
            return []
        return {"totalRecords": 100, "records": []}

    monkeypatch.setattr(main, "call", upstream)
    result = asyncio.run(main.engine_snapshot("tv"))
    assert result["queue_error"] and result["queue"] == []
