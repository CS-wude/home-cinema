import asyncio
import pytest
from backend.app.sources import SearchQuery, aggregate, make_source


def test_manual_private_link():
    url = "https://example.test/files/video?token=private"
    config = {
        "type": "manual",
        "url": "https://example.test/files/",
        "links": [{"title": "Video", "url": url, "protocol": "http"}],
    }
    adapter = make_source("configured", config)
    result = asyncio.run(aggregate(SearchQuery("video"), [adapter]))
    assert len(result["items"]) == 1
    assert "private" not in str(result)
    result = asyncio.run(
        aggregate(SearchQuery("video"), [adapter], include_private=True)
    )
    assert result["items"][0]["_private"]["_download_url"] == url


@pytest.mark.parametrize(
    "url",
    ["https://attacker.test/files/video", "https://example.test/files/%2e%2e/secret"],
)
def test_manual_rejects_unconfigured_location(url):
    with pytest.raises(ValueError):
        make_source(
            "s",
            {
                "type": "manual",
                "url": "https://example.test/files/",
                "links": [{"title": "Video", "protocol": "http", "url": url}],
            },
        )


def test_local_worker_duplicate_and_staged_bytes(tmp_path):
    from backend.app.transfers import TransferStore, TransferHandler
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from backend.app.worker import Worker

    auth = AuthStore(tmp_path / "db")
    admin = auth.bootstrap("owner", "strong-owner-password")
    store = TransferStore(auth.path)
    source = store.save(
        admin, name="local", type="local", config={"root": str(tmp_path)}
    )
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"actual media")
    store.cache_candidate(
        admin,
        source["id"],
        {"protocol": "local", "candidate_id": "test"},
        {"_local_path": str(path)},
    )
    row = store.submit(admin, "test")
    assert store.submit(admin, "test") == row
    worker = Worker(
        store, {"source_transfer": TransferHandler(Settings(auth.path, "a" * 32))}
    )
    assert worker.run_once()
    assert store.owned(admin)[0]["state"] == "staged"
    assert (
        tmp_path / "staging" / row["id"] / "movie.mkv"
    ).read_bytes() == path.read_bytes()


def fixture_transfer(tmp_path, protocol, url):
    from backend.app.transfers import TransferStore
    from backend.app.auth import AuthStore
    from backend.app.config import Settings

    auth = AuthStore(tmp_path / "db")
    admin = auth.bootstrap("owner", "strong-owner-password")
    repo = TransferStore(auth.path)
    source = repo.save(
        admin, name="test", type="torznab", config={"url": "http://source.test/api"}
    )
    repo.cache_candidate(
        admin,
        source["id"],
        {"protocol": protocol, "candidate_id": "candidate"},
        {"_download_url": url},
    )
    row = repo.submit(admin, "candidate")
    settings = Settings(
        auth.path,
        "a" * 32,
        {
            "qbittorrent": {"url": "http://qbit.test"},
            "sabnzbd": {"url": "http://sab.test", "api_key": "secret"},
        },
    )
    return auth, admin, repo, row, settings


@pytest.mark.parametrize("protocol", ["torrent", "usenet"])
def test_ambiguous_submission_reconciles_without_duplicate(tmp_path, protocol):
    import hashlib
    import httpx
    from backend.app.transfers import TransferHandler
    from backend.app.worker import Worker

    auth, admin, repo, row, settings = fixture_transfer(
        tmp_path, protocol, "http://source.test/api/download?token=PRIVATE"
    )
    assert "PRIVATE" not in repo.get(row["id"])["payload"]
    writes = []
    info = b"d4:name4:teste"

    def service(request):
        path = request.url.path
        if request.url.host == "source.test":
            body = (
                b"d4:info" + info + b"e"
                if protocol == "torrent"
                else b"<nzb><file><segments><segment>msg</segment></segments></file></nzb>"
            )
            return httpx.Response(200, content=body)
        if request.method == "POST":
            assert (
                b"item.torrent" if protocol == "torrent" else b".nzb"
            ) in request.content
            writes.append(path)
            raise httpx.ReadTimeout("unknown")
        if protocol == "torrent":
            return httpx.Response(
                200, json=[{"hash": hashlib.sha1(info).hexdigest()}] if writes else []
            )
        mode = request.url.params["mode"]
        return httpx.Response(
            200,
            json={
                mode: {"slots": [{"filename": "cinema-" + row["id"]}] if writes else []}
            },
        )

    handler = TransferHandler(settings, transport=httpx.MockTransport(service))
    assert Worker(repo, {"source_transfer": handler}).run_once()
    assert repo.owned(admin)[0]["state"] == "uncertain"
    now = repo.get(row["id"])["next_run_at"] + 1
    handler = TransferHandler(settings, transport=httpx.MockTransport(service))
    assert Worker(repo, {"source_transfer": handler}).run_once(now=now)
    assert repo.owned(admin)[0]["state"] == "submitted"
    assert len(writes) == 1


def test_disabled_source_and_child_forbidden(tmp_path):
    import httpx
    from backend.app.transfers import TransferHandler
    from backend.app.worker import Worker

    auth, admin, repo, row, settings = fixture_transfer(
        tmp_path, "http", "http://source.test/api/movie.mkv"
    )
    child = auth.create_member(admin, "child", "strong-child-password", "child")
    with pytest.raises(PermissionError):
        repo.submit(child, "candidate")
    with repo.transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
    handler = TransferHandler(
        settings,
        transport=httpx.MockTransport(
            lambda request: pytest.fail("unexpected request")
        ),
    )
    Worker(repo, {"source_transfer": handler}).run_once()
    assert repo.owned(admin)[0]["state"] == "failed"


@pytest.mark.parametrize("invalid", [False, True])
def test_http_resume_after_restart(tmp_path, invalid):
    import httpx
    from backend.app.transfers import TransferHandler
    from backend.app.worker import Worker

    auth, admin, repo, row, settings = fixture_transfer(
        tmp_path, "http", "http://source.test/api/movie.mkv"
    )
    block = b"a" * 65536

    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield block
            raise httpx.ReadError("interrupted")

    def first(request):
        return httpx.Response(200, headers={"ETag": '"v1"'}, stream=Broken())

    def second(request):
        if invalid and "range" not in request.headers:
            return httpx.Response(200, content=block + b"z")
        assert request.headers["range"] == "bytes=65536-"
        if invalid:
            return httpx.Response(416)
        assert request.headers["if-range"] == '"v1"'
        return httpx.Response(
            206,
            headers={"Content-Range": "bytes 65536-65536/65537", "ETag": '"v1"'},
            content=b"z",
        )

    Worker(
        repo,
        {
            "source_transfer": TransferHandler(
                settings, transport=httpx.MockTransport(first)
            )
        },
    ).run_once()
    Worker(
        repo,
        {
            "source_transfer": TransferHandler(
                settings, transport=httpx.MockTransport(second)
            )
        },
    ).run_once(now=repo.get(row["id"])["next_run_at"] + 1)
    assert repo.owned(admin)[0]["state"] == "staged"
    assert (tmp_path / "staging" / row["id"] / "movie.mkv").read_bytes() == block + b"z"


def test_import_requires_exact_staged_identity(tmp_path):
    import httpx
    from backend.app.transfers import TransferHandler, import_staged
    from backend.app.worker import Worker

    auth, admin, repo, row, settings = fixture_transfer(
        tmp_path, "http", "http://source.test/api/Movie.mkv"
    )
    handler = TransferHandler(
        settings,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=b"movie")
        ),
    )
    Worker(repo, {"source_transfer": handler}).run_once()
    settings.service_connections["radarr"] = {
        "url": "http://arr.test",
        "api_key": "private",
    }
    key = {"kind": "movie", "provider": "tmdb", "external_id": "10"}
    staged = str(tmp_path / "staging" / row["id"] / "Movie.mkv")
    seen = []

    def arr(req):
        if req.method == "POST":
            with pytest.raises(ValueError):
                repo.owned(admin, row["id"], "cancel")
            seen.append(req.content)
            return httpx.Response(200, json={"id": 2})
        return httpx.Response(
            200,
            json=[
                {
                    "path": staged,
                    "movie": {"id": 7, "tmdbId": 10},
                    "quality": {},
                    "languages": [],
                }
            ],
        )

    with pytest.raises(ValueError):
        import_staged(
            settings,
            admin,
            row["id"],
            {**key, "external_id": "99"},
            None,
            transport=httpx.MockTransport(arr),
        )
    assert not seen
    result = import_staged(
        settings, admin, row["id"], key, None, transport=httpx.MockTransport(arr)
    )
    assert result["state"] == "import_submitted" and len(seen) == 1
    with pytest.raises(ValueError):
        import_staged(
            settings, admin, row["id"], key, None, transport=httpx.MockTransport(arr)
        )


def test_magnet_existing_hash_is_not_added_again(tmp_path):
    import httpx
    from backend.app.transfers import TransferHandler
    from backend.app.worker import Worker

    btih = "0123456789abcdef0123456789abcdef01234567"
    _, admin, repo, row, settings = fixture_transfer(
        tmp_path, "torrent", "magnet:?xt=urn:btih:" + btih
    )
    settings.service_connections["qbittorrent"].update(
        username="cinema", password="hidden"
    )
    requests = []

    def service(req):
        requests.append(req.url.path)
        if req.url.path.endswith("auth/login"):
            return httpx.Response(
                200, text="Ok.", headers={"set-cookie": "SID=secret; Path=/"}
            )
        assert req.headers.get("cookie") == "SID=secret"
        assert req.url.params["hashes"] == btih
        return httpx.Response(200, json=[{"hash": btih}])

    Worker(
        repo,
        {
            "source_transfer": TransferHandler(
                settings, transport=httpx.MockTransport(service)
            )
        },
    ).run_once()
    assert requests == ["/api/v2/auth/login", "/api/v2/torrents/info"]
    assert repo.owned(admin)[0]["state"] == "submitted"


def test_foreign_transfer_cancellation_and_retry_blocked(tmp_path):
    auth, admin, repo, row, _ = fixture_transfer(tmp_path, "torrent", "magnet:?invalid")
    member = auth.create_member(admin, "another", "strong-member-password", "member")
    for action in ("cancel", "retry"):
        with pytest.raises(PermissionError):
            repo.owned(member, row["id"], action)
    assert repo.owned(member) == []
    assert repo.owned(admin, row["id"], "cancel")["state"] == "cancelled"
    assert repo.get(row["id"])["state"] == "cancelled"


@pytest.mark.parametrize("protocol", ["torrent", "usenet"])
def test_rejected_retry_and_remote_progress(tmp_path, protocol):
    import httpx
    from backend.app.transfers import TransferHandler, refresh_transfers
    from backend.app.worker import Worker

    digest = "a" * 40
    _, admin, repo, row, settings = fixture_transfer(
        tmp_path,
        protocol,
        (
            "magnet:?xt=urn:btih:" + digest
            if protocol == "torrent"
            else "http://source.test/api/nzb"
        ),
    )
    writes = []
    complete = False

    def service(request):
        if request.url.host == "source.test":
            return httpx.Response(
                200, content=b"<nzb><file><segment>1</segment></file></nzb>"
            )
        if request.method == "POST":
            writes.append(1)
            if protocol == "usenet":
                return httpx.Response(
                    200,
                    json={
                        "status": len(writes) > 1,
                        "nzo_ids": ["owned"] if len(writes) > 1 else [],
                    },
                )
            return httpx.Response(200, text="Ok." if len(writes) > 1 else "Fails.")
        if protocol == "usenet":
            mode = request.url.params["mode"]
            slots = [{"filename": "foreign", "status": "Completed"}]
            if len(writes) == 2 and mode == ("history" if complete else "queue"):
                slots.append(
                    {
                        "filename": "renamed by operator",
                        "nzo_id": "owned",
                        "status": "Completed" if complete else "Downloading",
                        "percentage": "37",
                    }
                )
            return httpx.Response(200, json={mode: {"slots": slots}})
        slots = [{"hash": "b" * 40, "progress": 1}]
        if len(writes) == 2:
            slots.append({"hash": digest, "progress": 1 if complete else 0.37})
        return httpx.Response(200, json=slots)

    transport = httpx.MockTransport(service)
    worker = Worker(
        repo, {"source_transfer": TransferHandler(settings, transport=transport)}
    )
    worker.run_once()
    assert repo.owned(admin)[0]["state"] == "failed"
    repo.owned(admin, row["id"], "retry")
    interrupted = repo.claim_next("crashed-worker")
    worker.handlers["source_transfer"].execute(interrupted)
    assert repo.owned(admin)[0]["state"] == "submitted"
    for complete, state, progress in [
        (False, "downloading", 0.37),
        (True, "downloaded", 1),
    ]:
        assert refresh_transfers(settings, transport=transport) == 1
        facts = repo.owned(admin)[0]
        assert (facts["state"], facts["progress"]) == (state, progress)
        assert "owned" not in str(facts)
    worker.run_once(now=interrupted["lease_until"] + 1)
    assert repo.get(row["id"])["state"] == "succeeded"
    assert len(writes) == 2


def test_candidate_policy_checked_before_first_submission(tmp_path):
    _, admin, repo, row, _ = fixture_transfer(
        tmp_path, "http", "http://source.test/api/media"
    )
    with repo.transaction() as con:
        source_id = con.execute("SELECT id FROM sources").fetchone()[0]
    for candidate in ("candidate", "new"):
        repo.cache_candidate(
            admin,
            source_id,
            {"candidate_id": candidate, "policy_id": "deleted-policy"},
            {},
        )
    assert repo.submit(admin, "candidate") == row
    with pytest.raises(ValueError, match="Unknown policy"):
        repo.submit(admin, "new")
    assert len(repo.owned(admin)) == 1
