from fastapi.testclient import TestClient


def test_v1_error_and_legacy_compatibility(tmp_path):
    from backend.app.main import create_app

    from backend.app.config import Settings

    client = TestClient(
        create_app(
            Settings(tmp_path / "db.sqlite", "test-token-for-family-cinema-123456")
        )
    )
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/health").json() == client.get("/api/health").json()
    response = client.get("/api/v1/requests")
    assert response.status_code == 401
    assert response.json()["error"] == {
        "code": "unauthorized",
        "message": "访问口令不正确",
        "retryable": False,
    }
    assert client.get("/api/requests").json()["detail"] == "访问口令不正确"


def test_versioned_workflow_uses_same_engine_and_unified_errors(monkeypatch, tmp_path):
    from backend.app.main import create_app
    from backend.app.routers import legacy
    from backend.tests.ui_fixture import upstream

    monkeypatch.setattr(legacy, "DATA", tmp_path)
    monkeypatch.setattr(legacy, "call", upstream)
    monkeypatch.setenv("CINEMA_TOKEN", "test-token-for-family-cinema-123456")
    monkeypatch.setenv("JELLYFIN_USER_ID", "abc123")
    c = TestClient(create_app())
    headers = {"Authorization": "Bearer test-token-for-family-cinema-123456"}
    assert (
        c.get("/api/v1/discover?q=test&kind=tv", headers=headers).json()["titles"][
            "items"
        ][0]["id"]
        == 22
    )
    assert c.get("/api/v1/readiness", headers=headers).status_code == 200
    assert (
        c.post("/api/v1/requests", headers=headers, json={"kind": "invalid"}).json()[
            "error"
        ]["code"]
        == "invalid_request"
    )
    assert c.get("/api/v1/tracking", headers=headers).json() == []
