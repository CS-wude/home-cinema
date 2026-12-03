import asyncio
from datetime import datetime, timezone
import pytest


def test_calendar_only_includes_current_members_visible_subscriptions(
    tmp_path, monkeypatch
):
    from backend.app.calendar import calendar_for
    from backend.app.auth import AuthStore
    from backend.app.subscriptions import FamilyStore
    from backend.app.routers import legacy

    family = FamilyStore(tmp_path / "db.sqlite")
    auth = AuthStore(family.path)
    admin = auth.bootstrap("owner", "strong-owner-password")
    member = auth.create_member(admin, "member", "strong-member-password", "member")
    key = {"kind": "tv", "provider": "tvdb", "external_id": "1"}
    family.cache_media(key, {"title": "My Show"}, rating=6)
    req = family.request_media(member, key, {"mode": "all_regular"})
    family.approve_request(admin, req["id"], 1)

    async def upstream(*args, **kw):
        return [
            {
                "id": 1,
                "series": {"tvdbId": 1, "title": "My Show"},
                "seasonNumber": 1,
                "episodeNumber": 1,
                "title": "Episode",
                "airDateUtc": "2026-12-03T01:00:00Z",
            },
            {
                "id": 2,
                "series": {"tvdbId": 2, "title": "Someone Else"},
                "seasonNumber": 1,
                "episodeNumber": 1,
                "title": "Hidden",
                "airDateUtc": "2026-12-03T01:00:00Z",
            },
        ]

    monkeypatch.setattr(legacy, "call", upstream)
    result = asyncio.run(
        calendar_for(
            family,
            member,
            datetime(2026, 12, 2, tzinfo=timezone.utc),
            datetime(2026, 12, 5, tzinfo=timezone.utc),
        )
    )
    assert len(result) == 1 and result[0]["title"] == "My Show"
    with pytest.raises(ValueError):
        asyncio.run(
            calendar_for(family, member, datetime(2026, 12, 2), datetime(2026, 12, 5))
        )


def test_calendar_respects_selected_season(tmp_path, monkeypatch):
    from backend.app.calendar import calendar_for
    from backend.app.auth import AuthStore
    from backend.app.subscriptions import FamilyStore
    from backend.app.routers import legacy

    s = FamilyStore(tmp_path / "db")
    a = AuthStore(s.path).bootstrap("owner", "strong-owner-password")
    key = {"kind": "tv", "provider": "tvdb", "external_id": "12"}
    s.cache_media(key, {"title": "show"}, rating=6)
    s.request_media(a, key, {"mode": "seasons", "seasons": [2]})

    async def upstream(*args, **kwargs):
        return [
            {"series": {"tvdbId": 12}, "seasonNumber": n, "episodeNumber": 1}
            for n in (1, 2)
        ]

    monkeypatch.setattr(legacy, "call", upstream)
    rows = asyncio.run(
        calendar_for(
            s,
            a,
            datetime(2026, 12, 2, tzinfo=timezone.utc),
            datetime(2026, 12, 5, tzinfo=timezone.utc),
        )
    )
    assert [r["season"] for r in rows] == [2]
