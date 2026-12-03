import pytest
from backend.app.rules import candidate_matches


@pytest.mark.parametrize(
    "field", ["size", "languages", "resolution", "subtitle_languages"]
)
def test_required_metadata(field):
    policy = dict(
        min_size=1,
        max_size=20,
        languages=["en"],
        resolutions=["1080p"],
        subtitle_languages=["zh"],
    )
    candidate = dict(
        size=10,
        languages=["EN"],
        resolution="1080p",
        subtitle_languages=["zh"],
        title="en 1080p zh",
    )
    assert candidate_matches(policy, candidate)
    del candidate[field]
    assert not candidate_matches(policy, candidate)


def test_household_revision_and_resubscription(tmp_path):
    import json
    from backend.app.auth import AuthStore
    from backend.app.subscriptions import FamilyStore

    family = FamilyStore(tmp_path / "db")
    auth = AuthStore(family.path)
    admin = auth.bootstrap("owner", "strong-owner-password")
    member = auth.create_member(admin, "member", "strong-member-password", "member")
    key = {"kind": "movie", "provider": "tmdb", "external_id": "5"}
    scope = {"mode": "all_regular"}
    family.cache_media(key, {"title": "Film"}, rating=6)
    with family.transaction() as con:
        for id, profile in [("one", 92), ("two", 1)]:
            con.execute(
                "INSERT INTO quality_policies VALUES(?,1,1,?)",
                (id, json.dumps(dict(kind="movie", quality_profile_id=profile))),
            )
    first = family.request_media(admin, key, scope, "one")
    pending = family.request_media(member, key, scope, "two")
    with pytest.raises(ValueError, match="conflict"):
        family.approve_request(admin, pending["id"], 1)
    with family.transaction() as con:
        con.execute("UPDATE quality_policies SET revision=2")
    with pytest.raises(ValueError, match="revision"):
        family.approve_request(admin, pending["id"], 1)
    sub = family.subscriptions(admin)[0]
    assert json.loads(sub["policy_snapshot"])["revision"] == 1
    family.unsubscribe(admin, sub["id"], 1)
    second = family.request_media(admin, key, scope, "two")
    assert second["id"] != first["id"] and second["policy_id"] == "two"


def test_manual_quality_mismatch_makes_no_writes():
    import asyncio
    from backend.app.engines.base import (
        MediaKey,
        SubscriptionScope,
        UnownedEngineRecord,
    )
    from backend.app.engines.radarr import Radarr

    async def call(name, path, method="GET", payload=None, params=None):
        assert method == "GET"
        if path.endswith("/movie"):
            return [{"tmdbId": 2, "id": 3, "tags": [], "qualityProfileId": 1}]
        return []

    adapter = Radarr(call=call)
    adapter.explicit_profile = 3
    with pytest.raises(UnownedEngineRecord):
        asyncio.run(
            adapter.apply_subscription(
                MediaKey("movie", "tmdb", 2),
                SubscriptionScope(all_regular=True),
                "approval",
            )
        )


def test_repeated_torznab_languages():
    from backend.app.sources import parse_torznab

    xml = b'<rss><item><attr name="language" value="en"/><attr name="language" value="de"/><attr name="subtitles" value="en"/><attr name="subtitles" value="zh"/></item></rss>'
    assert candidate_matches(
        dict(languages=["en", "de"], subtitle_languages=["en", "zh"]),
        parse_torznab(xml, "test")[0],
    )


def test_cancellation_after_snapshot_restores_owned_default_on_next_run(
    tmp_path, monkeypatch
):
    import asyncio
    import json
    from backend.app.auth import AuthStore
    from backend.app.engines.handler import SyncSubscriptionHandler
    from backend.app.engines.radarr import Radarr
    from backend.app.subscriptions import FamilyStore

    store = FamilyStore(tmp_path / "db")
    auth = AuthStore(store.path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    member = auth.create_member(owner, "member", "strong-member-password", "member")
    key = dict(kind="movie", provider="tmdb", external_id="5")
    store.cache_media(key, {"title": "Film"}, rating=6)
    scope = dict(mode="all_regular")
    store.request_media(owner, key, scope)
    with store.transaction() as con:
        con.execute(
            "INSERT INTO quality_policies VALUES('b',1,1,?)",
            (json.dumps(dict(kind="movie", quality_profile_id=8)),),
        )
    pending = store.request_media(member, key, scope, "b")
    job = store.approve_request(owner, pending["id"], 1)
    subscription = store.subscriptions(member)[0]
    record = dict(tmdbId=5, id=2, tags=[1], qualityProfileId=8, monitored=True)

    async def call(name, path, method="GET", payload=None, params=None):
        if path.endswith("/movie"):
            return [record]
        if path.endswith("/tag"):
            return [dict(id=1, label="home-cinema")]
        if path.endswith("/qualityprofile"):
            return [dict(id=3)]
        assert method == "PUT" and path.endswith("/movie/2")
        record.update(payload)

    handler = SyncSubscriptionHandler(
        store, radarr=Radarr(call=call, quality_profile=3)
    )
    read = store.desired_state

    def cancel_after_read(identity):
        state = read(identity)
        store.unsubscribe(member, subscription["id"], 1)
        return state

    monkeypatch.setattr(store, "desired_state", cancel_after_read)
    assert handler.context(job)[0].explicit_profile == 8
    monkeypatch.setattr(store, "desired_state", read)
    adapter, media, intent, *_ = handler.context(job)
    assert not asyncio.run(adapter.reconcile("cancel", media, intent))
    asyncio.run(adapter.apply_subscription(media, intent, "cancel"))
    assert record["qualityProfileId"] == 3
