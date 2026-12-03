from datetime import datetime, timedelta, timezone
import pytest


def test_late_device_update_cannot_rewind_new_session(tmp_path):
    from backend.app.progress import ProgressStore
    from backend.app.auth import AuthStore

    store = ProgressStore(tmp_path / "db.sqlite")
    actor = AuthStore(store.path).bootstrap("owner", "strong-owner-password")
    now = datetime.now(timezone.utc)
    with store.transaction() as con:
        for id, created in [("old", now - timedelta(seconds=10)), ("new", now)]:
            con.execute(
                "INSERT INTO playback_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    id,
                    actor.user_id,
                    "abc",
                    "device",
                    created.isoformat(),
                    (now + timedelta(hours=1)).isoformat(),
                    1,
                    None,
                    "direct",
                    "/video",
                    "def",
                    None,
                ),
            )
    update = {
        "item_id": "abc",
        "session_id": "old",
        "device_id": "device",
        "sequence": 1,
        "position_ticks": 50,
        "duration_ticks": 100,
        "finished": False,
    }
    store.save_progress(actor, update)
    store.save_progress(
        actor, {**update, "session_id": "new", "sequence": 1, "position_ticks": 80}
    )
    result = store.save_progress(
        actor, {**update, "sequence": 999, "position_ticks": 10}
    )
    assert result["position_ticks"] == 80 and result["session_id"] == "new"
    assert (
        store.save_progress(
            actor, {**update, "session_id": "new", "sequence": 1, "position_ticks": 20}
        )["position_ticks"]
        == 80
    )
    with pytest.raises(PermissionError):
        store.save_progress(actor, {**update, "item_id": "other"})


def test_progress_revoked_playback_is_rejected(tmp_path):
    from backend.app.progress import ProgressStore
    from backend.app.auth import AuthStore

    store = ProgressStore(tmp_path / "db.sqlite")
    actor = AuthStore(store.path).bootstrap("owner", "strong-owner-password")
    now = datetime.now(timezone.utc)
    with store.transaction() as con:
        con.execute(
            "INSERT INTO playback_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "revoked",
                actor.user_id,
                "abc",
                "device",
                now.isoformat(),
                (now + timedelta(hours=1)).isoformat(),
                1,
                now.isoformat(),
                "direct",
                "/video",
                "def",
                None,
            ),
        )
    with pytest.raises(PermissionError):
        store.save_progress(
            actor,
            {
                "item_id": "abc",
                "session_id": "revoked",
                "device_id": "device",
                "sequence": 1,
                "position_ticks": 1,
                "duration_ticks": 100,
                "finished": False,
            },
        )


@pytest.mark.anyio
async def test_new_playback_does_not_delete_session_referenced_by_progress(
    tmp_path, monkeypatch
):
    from backend.app import playback
    from backend.app.progress import ProgressStore
    from backend.app.auth import AuthStore, Principal
    from backend.app.playback import PlaybackStart

    path = tmp_path / "db.sqlite"
    store = ProgressStore(path)
    owner = AuthStore(path).bootstrap("owner", "strong-owner-password")
    item = "a" * 32
    user = "b" * 32
    now = datetime.now(timezone.utc)
    with store.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?", (user, owner.user_id)
        )
        con.execute(
            "INSERT INTO playback_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "old",
                owner.user_id,
                item,
                "device",
                (now - timedelta(hours=2)).isoformat(),
                (now + timedelta(seconds=1)).isoformat(),
                1,
                None,
                "direct",
                "/video",
                user,
                None,
            ),
        )
    owner = Principal(owner.user_id, "admin", 1, "UTC", user)
    store.save_progress(
        owner,
        {
            "item_id": item,
            "session_id": "old",
            "device_id": "device",
            "sequence": 1,
            "position_ticks": 50,
            "duration_ticks": 100,
            "finished": False,
        },
    )
    with store.transaction() as con:
        con.execute(
            "UPDATE playback_sessions SET expires_at=? WHERE id=?",
            ((now - timedelta(seconds=1)).isoformat(), "old"),
        )

    async def entitled(*a):
        return {"Id": item}

    async def call(*a, **kw):
        return {
            "MediaSources": [
                {"Id": "source", "Protocol": "File", "SupportsDirectPlay": True}
            ]
        }

    monkeypatch.setattr(playback, "database_path", lambda: path)
    monkeypatch.setattr(playback, "entitled_item", entitled)
    monkeypatch.setattr(playback.components, "call", call)
    monkeypatch.setattr(playback.components, "config", lambda _: "https://media.test")
    result = await playback.start_playback(
        owner, PlaybackStart(item_id=item, device_id="device")
    )
    assert result.id
    assert store.list_progress(owner)[0]["position_ticks"] == 50
