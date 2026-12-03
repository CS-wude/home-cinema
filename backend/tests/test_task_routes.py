from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.config import Settings
from backend.app.auth import AuthStore
from backend.app.personal import PersonalStore


def test_manual_retry_owns_approved_intent_and_checks_stale_version(tmp_path):
    settings = Settings(tmp_path / "db", "bootstrap-token-long-enough-12345")
    app = create_app(settings)
    s = PersonalStore(settings.database_path)
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    other = a.create_member(owner, "other", "strong-other-password", "member")
    key = {"kind": "movie", "provider": "tmdb", "external_id": "12"}
    s.cache_media(key, {"title": "film"}, rating=6)
    req = s.request_media(owner, key, {"mode": "all_regular"})
    with s.transaction() as con:
        con.execute("UPDATE jobs SET state='failed' WHERE id=?", (req["task_id"],))
    own = {
        "Authorization": "Bearer "
        + a.login("owner", "strong-owner-password", device_id="one")["access_token"]
    }
    otherheaders = {
        "Authorization": "Bearer "
        + a.login("other", "strong-other-password", device_id="two")["access_token"]
    }
    with TestClient(app) as c:
        assert c.get("/api/v1/tasks", headers=otherheaders).json() == []
        task = c.get("/api/v1/tasks", headers=own).json()[0]
        assert task["can_retry"] and "payload" not in task
        assert (
            c.post(
                "/api/v1/tasks/" + task["id"] + "/retry",
                headers=otherheaders,
                json={"version": task["version"]},
            ).status_code
            == 404
        )
        response = c.post(
            "/api/v1/tasks/" + task["id"] + "/retry",
            headers=own,
            json={"version": task["version"]},
        )
        assert response.status_code == 200 and response.json()["needs_reconcile"]
        assert (
            c.post(
                "/api/v1/tasks/" + task["id"] + "/retry",
                headers=own,
                json={"version": task["version"]},
            ).status_code
            == 409
        )
