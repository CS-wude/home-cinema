import asyncio
import pytest


def test_source_secrets_encrypted_and_candidates_expire(tmp_path):
    from backend.app.source_store import SourceStore
    from backend.app.auth import AuthStore

    auth = AuthStore(tmp_path / "db.sqlite")
    admin = auth.bootstrap("owner", "strong-owner-password")
    store = SourceStore(auth.path)
    source = store.save(
        admin,
        name="Source",
        type="torznab",
        config={"url": "http://source.test/api", "api_key": "TOPSECRET"},
    )
    assert "TOPSECRET" not in str(store.list_for(admin))
    assert "TOPSECRET" not in (tmp_path / "db.sqlite").read_bytes().decode("latin1")
    store.cache_candidate(
        admin,
        source["id"],
        {"candidate_id": "abc", "title": "Movie", "source_id": source["id"]},
        {"_download_url": "http://source.test/?key=TOPSECRET"},
        now=0,
    )
    assert store.resolve_candidate(admin, "abc", now=1)["_download_url"].endswith(
        "TOPSECRET"
    )
    with pytest.raises(ValueError):
        store.resolve_candidate(admin, "abc", now=10000)


def test_candidate_user_and_revision_are_checked(tmp_path):
    from backend.app.source_store import SourceStore
    from backend.app.auth import AuthStore

    auth = AuthStore(tmp_path / "db.sqlite")
    admin = auth.bootstrap("owner", "strong-owner-password")
    member = auth.create_member(admin, "member", "strong-member-password", "member")
    store = SourceStore(auth.path)
    source = store.save(
        admin, name="Source", type="torznab", config={"url": "http://source.test/api"}
    )
    store.cache_candidate(
        admin,
        source["id"],
        {"candidate_id": "abc"},
        {"_download_url": "http://source.test/a"},
        now=0,
    )
    with pytest.raises(PermissionError):
        store.resolve_candidate(member, "abc", now=1)
    store.save(
        admin,
        id=source["id"],
        revision=1,
        name="Source",
        type="torznab",
        config={"url": "http://other.test/api"},
    )
    with pytest.raises(ValueError):
        store.resolve_candidate(admin, "abc", now=1)


def test_config_change_during_search_does_not_cache_old_candidate(
    tmp_path, monkeypatch
):
    from backend.app import source_store
    from backend.app.auth import AuthStore
    from backend.app.sources import Source, SearchQuery

    auth = AuthStore(tmp_path / "db.sqlite")
    admin = auth.bootstrap("owner", "strong-owner-password")
    store = source_store.SourceStore(auth.path)
    source = store.save(
        admin, name="Source", type="torznab", config={"url": "http://old.test/api"}
    )

    class Changed(Source):
        async def search(self, q):
            store.save(
                admin,
                id=source["id"],
                revision=1,
                name="Source",
                type="torznab",
                config={"url": "http://new.test/api"},
            )
            return [
                {
                    "title": "old",
                    "source_id": source["id"],
                    "reference": "old",
                    "size": 1,
                    "_download_url": "http://old.test/media",
                }
            ]

    monkeypatch.setattr(
        source_store, "make_source", lambda id, config: Changed(id, config)
    )
    result = asyncio.run(store.search(admin, SearchQuery("old")))
    assert result["items"] == [] and result["partial"]
