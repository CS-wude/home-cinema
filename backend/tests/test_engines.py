import asyncio

import pytest

from backend.app.engines.base import (
    MediaKey,
    SubscriptionScope,
    UnsupportedEngineOperation,
)
from backend.app.engines.qbittorrent import QBittorrent
from backend.app.engines.radarr import Radarr
from backend.app.engines.sonarr import Sonarr


def test_timeout_after_accept_does_not_duplicate():
    record = []
    calls = []

    async def call(name, path, method="GET", payload=None, params=None):
        if path.endswith("/movie") and method == "GET":
            return record
        if path.endswith("/movie/lookup/tmdb"):
            return {"tmdbId": 2, "title": "Test"}
        if path.endswith("/qualityprofile"):
            return [{"id": 7}]
        if path.endswith("/rootfolder"):
            return [{"path": "/movies"}]
        if path.endswith("/tag"):
            return [{"id": 1, "label": "home-cinema"}]
        if path.endswith("/movie") and method == "POST":
            calls.append(payload)
            record.append({**payload, "id": 3})
            raise TimeoutError()
        raise AssertionError((path, method))

    adapter = Radarr(call=call, quality_profile=7, root_folder="/movies")
    key = MediaKey("movie", "tmdb", 2)
    scope = SubscriptionScope(all_regular=True)
    with pytest.raises(TimeoutError):
        asyncio.run(adapter.apply_subscription(key, scope, "op"))
    assert asyncio.run(adapter.reconcile("op", key, scope)) is True
    assert len(calls) == 1


def test_external_unowned_movie_is_untouched():
    async def call(name, path, method="GET", payload=None, params=None):
        assert method == "GET"
        if path.endswith("/movie"):
            return [{"tmdbId": 2, "id": 3, "monitored": True, "tags": [9]}]
        return [{"id": 1, "label": "home-cinema"}]

    adapter = Radarr(call=call)
    result = asyncio.run(
        adapter.apply_subscription(
            MediaKey("movie", "tmdb", 2), SubscriptionScope(), "cancel"
        )
    )
    assert result.owned is False


def test_sonarr_selects_union_and_keeps_specials_opt_in():
    scope = SubscriptionScope.from_intents(
        [
            {"mode": "all_regular"},
            {
                "mode": "episodes",
                "episodes": [{"season": 0, "episode": 2, "order": "aired"}],
            },
            {"mode": "seasons", "seasons": [2]},
        ]
    )
    assert Sonarr.select_episode(scope, {"seasonNumber": 3, "episodeNumber": 3})
    assert Sonarr.select_episode(scope, {"seasonNumber": 0, "episodeNumber": 2})
    assert not Sonarr.select_episode(scope, {"seasonNumber": 0, "episodeNumber": 1})


@pytest.mark.parametrize("order", ["dvd", "absolute"])
def test_unsupported_order(order):
    with pytest.raises(UnsupportedEngineOperation):
        SubscriptionScope.from_intents(
            [
                {
                    "mode": "episodes",
                    "episodes": [{"season": 1, "episode": 1, "order": order}],
                }
            ]
        )


@pytest.mark.parametrize(
    ("version", "flag"), [("v4.6.7", "paused"), ("v5.0.1", "stopped")]
)
def test_qbit_version_specific_add(version, flag):
    digest = "b" * 40
    calls = []

    async def call(name, path, method="GET", payload=None, params=None):
        if path.endswith("version"):
            return version
        if path.endswith("info"):
            return [{"hash": digest}] if calls else []
        calls.append(payload)
        return "Ok."

    assert (
        asyncio.run(
            QBittorrent(call=call).add("magnet:?xt=urn:btih:" + digest, stopped=True)
        )
        == digest
    )
    assert calls == [{"urls": "magnet:?xt=urn:btih:" + digest, flag: "true"}]


def test_qbit_rejects_unconfigured_protocol_before_io():
    with pytest.raises(UnsupportedEngineOperation):
        asyncio.run(QBittorrent().add("https://example.com/file.nzb"))


def test_sonarr_updates_each_episode_and_ignores_partial_import():
    series = {
        "tvdbId": 2,
        "id": 3,
        "tags": [1],
        "monitored": True,
        "monitorNewItems": "none",
        "seasons": [{"seasonNumber": 1, "monitored": False}],
    }
    episodes = [
        {
            "id": num,
            "seasonNumber": 1,
            "episodeNumber": num,
            "hasFile": num == 1,
            "monitored": watched,
        }
        for num, watched in enumerate((True, False, True), start=1)
    ]
    writes = []

    async def call(name, path, method="GET", payload=None, params=None):
        if method == "PUT":
            writes.append(payload)
            for episode in episodes:
                if episode["id"] in payload["episodeIds"]:
                    episode["monitored"] = payload["monitored"]
            return []
        if path.endswith("/tag"):
            return [{"label": "home-cinema", "id": 1}]
        if path.endswith("/series"):
            return [series]
        if path.endswith("/episode"):
            return episodes
        raise AssertionError((path, method))

    key = MediaKey("tv", "tvdb", 2)
    scope = SubscriptionScope.from_intents(
        [
            {
                "mode": "episodes",
                "episodes": [{"season": 1, "episode": 1, "order": "aired"}],
            },
            {
                "mode": "episodes",
                "episodes": [{"season": 1, "episode": 2, "order": "aired"}],
            },
        ]
    )
    adapter = Sonarr(call=call)
    assert asyncio.run(adapter.reconcile("op", key, scope)) is False
    asyncio.run(adapter.apply_subscription(key, scope, "op"))
    assert writes == [
        {"episodeIds": [2], "monitored": True},
        {"episodeIds": [3], "monitored": False},
    ]
    assert asyncio.run(adapter.reconcile("op", key, scope)) is True


def test_holyarrs_verified_library_read_does_not_advertise_subscription_writes():
    from backend.app.engines.holyarrs import HolyArrs

    async def call(name, path, method="GET", payload=None, params=None):
        assert (name, path, method) == ("holyarrs", "/api/v1/titles", "GET")
        return []

    adapter = HolyArrs(call=call)
    assert asyncio.run(adapter.capabilities()) == {"library_read"}
    with pytest.raises(UnsupportedEngineOperation):
        asyncio.run(
            adapter.apply_subscription(
                MediaKey("movie", "tmdb", 2), SubscriptionScope(all_regular=True), "op"
            )
        )


def test_missing_quality_and_root_block_remote_write():
    from backend.app.engines.base import TerminalEngineError

    async def call(name, path, method="GET", payload=None, params=None):
        assert (path, method) == ("/api/v3/movie", "GET")
        return []

    with pytest.raises(TerminalEngineError):
        asyncio.run(
            Radarr(call=call, quality_profile="", root_folder="").apply_subscription(
                MediaKey("movie", "tmdb", 2), SubscriptionScope(all_regular=True), "op"
            )
        )


def test_worker_enforces_engine_binding_across_subscription_changes(tmp_path):
    from datetime import datetime, timezone

    from backend.app.auth import AuthStore
    from backend.app.engines.handler import SyncSubscriptionHandler
    from backend.app.subscriptions import FamilyStore, media_key
    from backend.app.worker import Worker

    store = FamilyStore(tmp_path / "cinema.sqlite")
    owner = AuthStore(store.path).bootstrap("owner", "owner-secret-password")
    key = {"kind": "movie", "provider": "tmdb", "external_id": "2"}
    store.cache_media(key, {"title": "Test"}, rating=12)
    request = store.request_media(owner, key, {"mode": "all_regular"})
    calls = []
    queue = []

    async def call(name, path, method="GET", payload=None, params=None):
        calls.append((name, path, method))
        if path.endswith("/command"):
            if method == "GET":
                return queue
            assert method == "POST"
            assert payload == {"name": "MoviesSearch", "movieIds": [3]}
            queue.append(
                {
                    "id": 7,
                    "name": "MoviesSearch",
                    "body": payload,
                    "queued": datetime.now(timezone.utc).isoformat(),
                }
            )
            raise TimeoutError()
        assert method == "GET"
        if path.endswith("/movie"):
            return [
                {"tmdbId": 2, "id": 3, "tags": [1], "monitored": True, "hasFile": False}
            ]
        return [{"label": "home-cinema", "id": 1}]

    worker = Worker(
        store,
        {"sync_subscription": SyncSubscriptionHandler(store, radarr=Radarr(call=call))},
    )
    assert worker.run_once()
    retry = store.get(request["task_id"])
    assert retry["state"] == "retry_wait"
    assert worker.run_once(now=retry["next_run_at"])
    assert store.get(request["task_id"])["state"] == "succeeded"
    assert sum(method == "POST" for _, _, method in calls) == 1
    with store.transaction() as con:
        row = con.execute(
            "SELECT engine FROM engine_assignments WHERE media_key=?", (media_key(key),)
        ).fetchone()
    assert row["engine"] == "radarr"

    class AlternateRadarr(Radarr):
        name = "holyarrs"

    subscription = store.subscriptions(owner)[0]
    store.unsubscribe(owner, subscription["id"], subscription["revision"])
    second = Worker(
        store,
        {
            "sync_subscription": SyncSubscriptionHandler(
                store, radarr=AlternateRadarr(call=call)
            )
        },
    )
    assert second.run_once()
    task = store.get_by_operation(
        f'subscription:{subscription["id"]}:cancel:{subscription["revision"]}'
    )
    assert task["state"] == "failed"
    assert all(name == "radarr" for name, _, _ in calls)


def test_future_scope_keeps_episode_that_aired_after_request():
    scope = SubscriptionScope.from_intents(
        [{"mode": "future", "future_since": 1735689600}]
    )
    assert Sonarr.select_episode(
        scope,
        {"seasonNumber": 1, "episodeNumber": 1, "airDateUtc": "2025-01-02T00:00:00Z"},
    )
    assert not Sonarr.select_episode(
        scope,
        {"seasonNumber": 1, "episodeNumber": 2, "airDateUtc": "2024-12-31T00:00:00Z"},
    )


def test_arr_search_reply_loss_is_recovered_from_command_queue(tmp_path):
    import time
    from datetime import datetime, timezone

    from backend.app.engines.search import SearchCommands
    from backend.app.subscriptions import FamilyStore

    calls = []
    queue = []

    async def call(name, path, method="GET", payload=None, params=None):
        assert path == "/api/v3/command"
        if method == "GET":
            return queue
        calls.append(payload)
        queue.append(
            {
                "id": 23,
                "name": payload["name"],
                "body": payload,
                "status": "completed",
                "queued": datetime.fromtimestamp(time.time(), timezone.utc).isoformat(),
            }
        )
        raise TimeoutError()

    store = FamilyStore(tmp_path / "cinema.sqlite")
    commands = SearchCommands(store)
    engine = Radarr(call=call)
    operation = "request:1:approve"
    payload = {"name": "MoviesSearch", "movieIds": [3]}
    with pytest.raises(TimeoutError):
        asyncio.run(commands.dispatch(engine, operation, payload))
    accepted = queue.pop()
    assert asyncio.run(commands.reconcile(engine, operation)) is None
    with pytest.raises(ConnectionError):
        asyncio.run(commands.dispatch(engine, operation, payload))
    queue.append(accepted)
    assert asyncio.run(commands.dispatch(engine, operation, payload)) is True
    assert calls == [payload]


def test_windows_worker_lock_uses_nonblocking_byte_range(tmp_path, monkeypatch):
    import errno
    import sys
    from types import SimpleNamespace

    from scripts import run_worker

    calls = []

    def locking(fd, mode, length):
        calls.append((fd, mode, length))
        if len(calls) > 1:
            raise OSError(errno.EACCES, "already locked")

    monkeypatch.setattr(run_worker, "os", SimpleNamespace(name="nt"))
    monkeypatch.setitem(
        sys.modules, "msvcrt", SimpleNamespace(LK_NBLCK=2, locking=locking)
    )
    with (tmp_path / "worker.lock").open("w+b") as lock:
        run_worker.acquire_lock(lock)
        assert calls == [(lock.fileno(), 2, 1)]
        with pytest.raises(BlockingIOError):
            run_worker.acquire_lock(lock)


@pytest.mark.parametrize(
    "name,key", [("MoviesSearch", "movieIds"), ("EpisodeSearch", "episodeIds")]
)
def test_search_deduplicates_overlapping_approvals(tmp_path, name, key):
    from backend.app.engines.search import SearchCommands
    from backend.app.subscriptions import FamilyStore

    posted = []

    async def call(service, path, method, payload, params):
        posted.append(payload)
        return {"id": len(posted)}

    journal = SearchCommands(FamilyStore(tmp_path / "db.sqlite"))
    adapter = Radarr(call=call)
    for operation, ids in (("first", [1, 2]), ("second", [2, 3]), ("third", [1])):
        assert asyncio.run(
            journal.dispatch(adapter, operation, {"name": name, key: ids})
        )
    assert [payload[key] for payload in posted] == [[1, 2], [3]]


@pytest.mark.parametrize("status", [429, 422])
def test_command_explicit_http_rejection(tmp_path, status):
    import httpx
    from fastapi import HTTPException
    from backend.app.engines.base import TerminalEngineError
    from backend.app.engines.search import SearchCommands
    from backend.app.subscriptions import FamilyStore

    calls = []

    async def call(service, path, method, payload, params):
        calls.append(method)
        if len(calls) == 1:
            response = httpx.Response(
                status, request=httpx.Request("POST", "https://example.invalid")
            )
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as error:
                raise HTTPException(502) from error
        return {"id": 2}

    journal = SearchCommands(FamilyStore(tmp_path / "db.sqlite"))
    adapter = Radarr(call=call)
    payload = {"name": "MoviesSearch", "movieIds": [1]}
    with pytest.raises(ConnectionError if status == 429 else TerminalEngineError):
        asyncio.run(journal.dispatch(adapter, "op", payload))
    if status == 429:
        assert asyncio.run(journal.dispatch(adapter, "op", payload))
        assert calls == ["POST", "POST"]


def test_manual_sonarr_superset_is_accepted_without_writes():
    seasons = [{"seasonNumber": number, "monitored": True} for number in (1, 2)]
    series = {"id": 1, "tvdbId": 2, "tags": [], "monitored": True, "seasons": seasons}
    episodes = [
        {"seasonNumber": number, "episodeNumber": 1, "id": number, "monitored": True}
        for number in (1, 2)
    ]

    async def call(name, path, method, payload, params):
        assert method == "GET"
        return {
            "/api/v3/series": [series],
            "/api/v3/tag": [],
            "/api/v3/episode": episodes,
        }[path]

    adapter = Sonarr(call=call)
    key = MediaKey("tv", "tvdb", 2)
    scope = SubscriptionScope(seasons=frozenset({1}))
    assert asyncio.run(adapter.apply_subscription(key, scope, "op")).owned is False
    assert asyncio.run(adapter.reconcile("op", key, scope))


@pytest.mark.parametrize("legacy_payload", [False, True])
def test_prior_approval_cannot_search_after_reactivation(tmp_path, legacy_payload):
    from backend.app.auth import AuthStore
    from backend.app.engines.handler import SyncSubscriptionHandler
    from backend.app.subscriptions import FamilyStore, media_key

    store = FamilyStore(tmp_path / "db.sqlite")
    owner = AuthStore(store.path).bootstrap("owner", "owner-secret-password")
    key = {"kind": "movie", "provider": "tmdb", "external_id": "2"}
    store.cache_media(key, {"title": "Test"}, rating=12)
    request = store.request_media(owner, key, {"mode": "all_regular"})
    job = store.get(request["task_id"])
    handler = SyncSubscriptionHandler(store)
    if legacy_payload:
        with store.transaction() as con:
            con.execute(
                "UPDATE jobs SET payload=json_remove(payload,'$.search_subscription_revision') WHERE id=?",
                (job["id"],),
            )
    assert handler.approved_scope(media_key(key), job["operation_key"]).all_regular
    subscription = store.subscriptions(owner)[0]
    store.unsubscribe(owner, subscription["id"], subscription["revision"])
    with store.transaction() as con:
        con.execute(
            "UPDATE subscriptions SET active=1, revision=revision+1 WHERE id=?",
            (subscription["id"],),
        )
    assert (
        SyncSubscriptionHandler(store).approved_scope(
            media_key(key), job["operation_key"]
        )
        is None
    )


def test_terminal_partial_overlap_dispatches_uncovered_episodes_once(tmp_path):
    from datetime import datetime, timezone

    from backend.app.engines.search import SearchCommands
    from backend.app.subscriptions import FamilyStore

    queue, posts = [], []

    async def call(name, path, method, payload, params):
        assert path == "/api/v3/command"
        if method == "GET":
            return queue
        posts.append(payload["episodeIds"])
        if payload["episodeIds"] == [1]:
            raise TimeoutError()
        return {"id": 10}

    store = FamilyStore(tmp_path / "db.sqlite")
    commands = SearchCommands(store)
    adapter = Sonarr(call=call)
    old = {"name": "EpisodeSearch", "episodeIds": [1]}
    season = {"name": "EpisodeSearch", "episodeIds": list(range(1, 11))}
    job = store.enqueue("terminal", "sync_subscription", {})
    lease = store.claim_next("worker")
    with pytest.raises(TimeoutError):
        asyncio.run(commands.dispatch(adapter, "terminal", old))
    assert store.fail(
        job["id"], "worker", lease["lease_token"], retryable=False, uncertain=True
    )
    assert store.get(job["id"])["state"] == "failed"
    assert asyncio.run(commands.reconcile(adapter, "terminal")) is None
    with pytest.raises(ConnectionError):
        asyncio.run(commands.dispatch(adapter, "season", season))
    assert posts == [[1], list(range(2, 11))]
    assert asyncio.run(commands.reconcile(adapter, "season")) is None
    queue.append(
        {
            "id": 9,
            "name": "EpisodeSearch",
            "body": old,
            "queued": datetime.now(timezone.utc).isoformat(),
        }
    )
    assert asyncio.run(commands.reconcile(adapter, "season")) is True
    assert posts == [[1], list(range(2, 11))]
