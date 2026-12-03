import pytest
from dataclasses import replace


@pytest.mark.anyio
async def test_background_provider_mapping_is_personal_and_exact(tmp_path, monkeypatch):
    from backend.app.availability import refresh_availability
    from backend.app.personal import PersonalStore
    from backend.app.auth import AuthStore
    from backend.app import playback
    from backend.app.routers import legacy

    s = PersonalStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    with s.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    key = {"kind": "movie", "provider": "tmdb", "external_id": "12"}
    s.cache_media(key, {"title": "same title"}, rating=6)
    s.request_media(owner, key, {"mode": "all_regular"})

    async def upstream(name, path, **kw):
        return {
            "Items": [
                {
                    "Id": "a" * 32,
                    "Name": "same title",
                    "Type": "Movie",
                    "ProviderIds": {"Tmdb": "99"},
                }
            ],
            "TotalRecordCount": 1,
        }

    async def entitled(actor, id, **kw):
        return {"Id": id, "Type": "Movie", "Name": "movie"}

    monkeypatch.setattr(legacy, "call", upstream)
    monkeypatch.setattr(playback, "entitled_item", entitled)
    await refresh_availability(s)
    assert s.tracking(owner)[0]["scanned"] is False

    async def correct(name, path, **kw):
        return {
            "Items": [
                {
                    "Id": "a" * 32,
                    "Name": "different title",
                    "Type": "Movie",
                    "ProviderIds": {"Tmdb": "12"},
                }
            ],
            "TotalRecordCount": 1,
        }

    monkeypatch.setattr(legacy, "call", correct)
    await refresh_availability(s)
    row = s.tracking(owner)[0]
    assert (
        row["scanned"] is True
        and row["media_item_id"] == "a" * 32
        and row["playback_capability"] == "eligible"
    )
