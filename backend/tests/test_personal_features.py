import pytest


def test_favorites_are_personal_and_recheck_child_policy(tmp_path):
    from backend.app.personal import PersonalStore
    from backend.app.auth import AuthStore
    from dataclasses import replace

    s = PersonalStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    child = a.create_member(owner, "child", "strong-child-password", "child")
    key = {"kind": "tv", "provider": "tvdb", "external_id": "12"}
    s.cache_media(key, {"title": "Show"}, rating=6)
    s.favorite(child, key)
    assert len(s.favorites(child)) == 1 and not s.favorites(owner)
    s.cache_media(key, {"title": "Show"}, rating=18)
    assert s.favorites(child) == []
    with pytest.raises(PermissionError):
        s.favorite(child, key)


def test_read_cursor_is_monotonic_and_recipient_scoped(tmp_path):
    from backend.app.personal import PersonalStore
    from backend.app.auth import AuthStore

    s = PersonalStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    other = a.create_member(owner, "other", "strong-other-password", "member")
    with s.transaction() as con:
        s.event(con, owner.user_id, "ready", "item")
        s.event(con, other.user_id, "ready", "secret")
    s.read_notifications(owner, 1000)
    s.read_notifications(owner, 0)
    rows = s.notifications(owner)
    assert len(rows) == 1 and rows[0]["read"]
    assert not s.notifications(other)[0]["read"]
