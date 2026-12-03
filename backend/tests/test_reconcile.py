import pytest


@pytest.mark.anyio
async def test_reconcile_without_page_open_emits_once_and_preserves_unknown(
    tmp_path, monkeypatch
):
    from backend.app import reconcile
    from backend.app.personal import PersonalStore
    from backend.app.auth import AuthStore

    s = PersonalStore(tmp_path / "db")
    a = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    key = {"kind": "movie", "provider": "tmdb", "external_id": "12"}
    s.cache_media(key, {"title": "Film"}, rating=6)
    s.request_media(a, key, {"mode": "all_regular"})

    async def snapshot(kind):
        return {
            "entities": [{"id": 3, "tmdbId": 12, "hasFile": True}],
            "queue": [],
            "queue_error": None,
        }

    monkeypatch.setattr(reconcile.legacy, "engine_snapshot", snapshot)
    await reconcile.reconcile_all(s)
    await reconcile.reconcile_all(s)
    assert s.tracking(a)[0]["state"] == "on_disk"
    assert (
        len([x for x in s.notifications(a) if x["kind"] == "media.state_changed"]) == 1
    )

    async def broken(kind):
        return {"error": "secret path"}

    monkeypatch.setattr(reconcile.legacy, "engine_snapshot", broken)
    await reconcile.reconcile_all(s)
    assert s.tracking(a)[0]["state"] == "unknown"
    assert "secret" not in str(s.tracking(a))
