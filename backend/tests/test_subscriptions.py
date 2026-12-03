import pytest


def identity(store):
    from backend.app.auth import AuthStore

    auth = AuthStore(store.path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    member = auth.create_member(owner, "member", "strong-member-password", "member")
    return owner, member


def test_unsubscribe_preserves_other_members(tmp_path):
    from backend.app.subscriptions import FamilyStore

    store = FamilyStore(tmp_path / "db.sqlite")
    owner, member = identity(store)
    key = {"kind": "tv", "provider": "tvdb", "external_id": "12"}
    store.cache_media(key, {"title": "Show"}, rating=6)
    first = store.request_media(owner, key, {"mode": "seasons", "seasons": [1]})
    second = store.request_media(member, key, {"mode": "seasons", "seasons": [2]})
    assert first["status"] == "approved" and second["status"] == "pending"
    task = store.approve_request(owner, second["id"], revision=1)
    assert task["state"] == "pending"
    assert store.approve_request(owner, second["id"], revision=2)["id"] == task["id"]
    assert len(store.subscriptions(member)) == 1
    store.unsubscribe(owner, store.subscriptions(owner)[0]["id"], revision=1)
    desired = store.desired_scopes(key)
    assert desired == [{"mode": "seasons", "seasons": [2]}]
    with pytest.raises(PermissionError):
        store.unsubscribe(
            member,
            store.subscriptions(owner, include_inactive=True)[0]["id"],
            revision=2,
        )


def test_reject_and_quota_never_enqueue_and_child_cannot_approve(tmp_path):
    from backend.app.subscriptions import FamilyStore
    from backend.app.auth import AuthStore

    store = FamilyStore(tmp_path / "db.sqlite")
    owner, member = identity(store)
    child = AuthStore(store.path).create_member(
        owner, "child", "strong-child-password", "child"
    )
    key = {"kind": "movie", "provider": "tmdb", "external_id": "1"}
    store.cache_media(key, {"title": "Film"}, rating=6)
    request = store.request_media(child, key, {"mode": "all_regular"})
    with pytest.raises(PermissionError):
        store.approve_request(child, request["id"], revision=1)
    store.reject_request(owner, request["id"], revision=1)
    assert not store.subscriptions(child)
    assert store.job_count() == 0
    with pytest.raises(ValueError):
        store.approve_request(owner, request["id"], revision=2)
    with pytest.raises(PermissionError):
        store.request_media(
            child,
            {"kind": "tv", "provider": "tvdb", "external_id": "999"},
            {"mode": "all_regular"},
        )


def test_scope_validation_and_request_idempotency(tmp_path):
    from backend.app.subscriptions import FamilyStore

    store = FamilyStore(tmp_path / "db.sqlite")
    owner, member = identity(store)
    key = {"kind": "tv", "provider": "tvdb", "external_id": "1"}
    store.cache_media(key, {"title": "Show"}, rating=12)
    a = store.request_media(
        member,
        key,
        {
            "mode": "episodes",
            "episodes": [{"season": 1, "episode": 2, "order": "aired"}],
        },
    )
    b = store.request_media(
        member,
        key,
        {
            "mode": "episodes",
            "episodes": [{"season": 1, "episode": 2, "order": "aired"}],
        },
    )
    assert a["id"] == b["id"]
    with pytest.raises(ValueError):
        store.request_media(member, key, {"mode": "seasons", "seasons": []})


def test_child_history_hides_media_after_policy_restriction(tmp_path, monkeypatch):
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from backend.app.subscriptions import FamilyStore
    from fastapi.testclient import TestClient

    path = tmp_path / "db.sqlite"
    family = FamilyStore(path)
    owner, member = identity(family)
    auth = AuthStore(path)
    child = auth.create_member(
        owner, "kid", "strong-child-password", "child", jellyfin_user_id="abc"
    )
    key = {"kind": "movie", "provider": "tmdb", "external_id": "1"}
    family.cache_media(key, {"title": "Now Restricted"}, rating=6)
    family.request_media(child, key, {"mode": "all_regular"})
    family.cache_media(key, {"title": "Now Restricted"}, rating=18)
    session = auth.login("kid", "strong-child-password", device_id="test")
    c = TestClient(create_app(Settings(path, "test-token-for-family-cinema-123456")))
    r = c.get(
        "/api/v1/family/requests",
        headers={"Authorization": "Bearer " + session["access_token"]},
    )
    assert r.status_code == 200 and "Now Restricted" not in r.text


def test_child_library_unknown_rating_is_hidden(tmp_path, monkeypatch):
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from backend.app.routers import legacy
    from fastapi.testclient import TestClient

    path = tmp_path / "db.sqlite"
    auth = AuthStore(path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    auth.create_member(
        owner, "kid", "strong-child-password", "child", jellyfin_user_id="abc"
    )

    async def upstream(*a, **kw):
        return {"Items": [{"Id": "def", "Name": "Hidden Unknown", "Type": "Movie"}]}

    monkeypatch.setattr(legacy, "call", upstream)
    token = auth.login("kid", "strong-child-password", device_id="test")["access_token"]
    c = TestClient(create_app(Settings(path, "test-token-for-family-cinema-123456")))
    r = c.get("/api/v1/family/library", headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200 and r.json() == []


def test_external_id_leading_zeroes_share_one_identity():
    from backend.app.subscriptions import media_key

    assert media_key(
        {"kind": "tv", "provider": "tvdb", "external_id": "001"}
    ) == media_key({"kind": "tv", "provider": "tvdb", "external_id": "1"})


def test_daily_quota_keeps_pending_requests_idempotent(tmp_path):
    from backend.app.subscriptions import FamilyStore

    s = FamilyStore(tmp_path / "db")
    owner, member = identity(s)
    first = None
    for i in range(1, 11):
        key = {"kind": "movie", "provider": "tmdb", "external_id": str(i)}
        s.cache_media(key, {"title": "film"}, rating=6)
        row = s.request_media(member, key, {"mode": "all_regular"})
        if i == 1:
            first = row
    assert (
        s.request_media(
            member,
            {"kind": "movie", "provider": "tmdb", "external_id": "1"},
            {"mode": "all_regular"},
        )["id"]
        == first["id"]
    )
    key = {"kind": "movie", "provider": "tmdb", "external_id": "11"}
    s.cache_media(key, {"title": "film"}, rating=6)
    with pytest.raises(ValueError):
        s.request_media(member, key, {"mode": "all_regular"})
    assert s.job_count() == 0
