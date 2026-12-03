import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.config import Settings
from backend.app.auth import AuthStore
from backend.app.db import connect


def test_home_prefers_own_platform_resume_and_filters_finished(tmp_path, monkeypatch):
    from backend.app import playback
    from backend.app.routers import legacy

    settings = Settings(tmp_path / "db", "bootstrap-token-long-enough-12345")
    app = create_app(settings)
    auth = AuthStore(settings.database_path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    with auth.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
        for id, finished in [("a" * 32, 0), ("c" * 32, 1)]:
            con.execute(
                "INSERT INTO playback_sessions(id,user_id,item_id,device_id,created_at,expires_at,policy_revision,mode,upstream_path,jellyfin_user_id) VALUES(?,?,?,?,?,?,1,?,?,?)",
                (
                    id,
                    owner.user_id,
                    id,
                    "phone",
                    "2026-01-01",
                    "2099-01-01",
                    "direct",
                    "private",
                    "b" * 32,
                ),
            )
            con.execute(
                "INSERT INTO playback_progress VALUES(?,?,?,?,?,?,?,?,?)",
                (owner.user_id, id, id, 1, 50, 100, finished, "2026-01-01", 1),
            )

    async def entitled(actor, id, **kw):
        return {"Id": id, "Name": "My Movie", "Type": "Movie", "RunTimeTicks": 100}

    async def upstream(*args, **kw):
        return {"Items": []}

    monkeypatch.setattr(playback, "entitled_item", entitled)
    monkeypatch.setattr(legacy, "call", upstream)
    session = auth.login("owner", "strong-owner-password", device_id="phone")
    with TestClient(app) as c:
        data = c.get(
            "/api/v1/family/home",
            headers={"Authorization": "Bearer " + session["access_token"]},
        ).json()
        assert [x["id"] for x in data["resume"]["items"]] == ["a" * 32]
        assert data["resume"]["items"][0]["progress"] == 0.5
