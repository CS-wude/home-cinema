from dataclasses import replace
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.config import Settings
from backend.app.auth import AuthStore
from backend.app.offline import OfflineStore


def test_device_identity_is_from_session_not_request(tmp_path, monkeypatch):
    from backend.app import playback

    settings = Settings(tmp_path / "db", "bootstrap-token-long-enough-12345")
    app = create_app(settings)
    auth = AuthStore(settings.database_path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    with auth.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("b" * 32, owner.user_id),
        )
    owner = replace(owner, jellyfin_user_id="b" * 32)
    s = OfflineStore(auth.path)
    grant = s.grant(owner, "a" * 32, "phone", "https://media.test/private")

    async def entitled(actor, id):
        return {"Id": id, "Type": "Movie"}

    monkeypatch.setattr(playback, "entitled_item", entitled)
    phone = auth.login("owner", "strong-owner-password", device_id="phone")
    laptop = auth.login("owner", "strong-owner-password", device_id="laptop")
    with TestClient(app) as c:
        ph = {"Authorization": "Bearer " + phone["access_token"]}
        lh = {"Authorization": "Bearer " + laptop["access_token"]}
        assert len(c.get("/api/v1/offline/grants", headers=ph).json()) == 1
        assert c.get("/api/v1/offline/grants", headers=lh).json() == []
        assert (
            c.get(
                f"/api/v1/offline/grants/{grant['id']}/download?device_id=phone",
                headers=lh,
            ).status_code
            == 403
        )
        assert (
            c.post(
                "/api/v1/devices/push",
                headers=lh,
                json={"device_id": "phone", "platform": "ios", "token": "private"},
            ).status_code
            == 403
        )
