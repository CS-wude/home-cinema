import pytest


def test_child_cannot_guess_hidden_media(tmp_path):
    from backend.app.auth import AuthStore, authorize_media

    store = AuthStore(tmp_path / "db.sqlite")
    admin = store.bootstrap("owner", "strong-owner-password")
    child = store.create_member(
        admin, "child", "strong-child-password", "child", jellyfin_user_id="abc"
    )
    with pytest.raises(PermissionError):
        authorize_media(child, rating=None)
    with pytest.raises(PermissionError):
        authorize_media(child, rating=18)
    authorize_media(child, rating=6)
    with pytest.raises(PermissionError):
        store.create_member(child, "other", "strong-other-password", "admin")


def test_session_revocation_password_hash_and_member_isolation(tmp_path):
    from backend.app.auth import AuthStore

    store = AuthStore(tmp_path / "db.sqlite")
    owner = store.bootstrap("owner", "strong-owner-password")
    with pytest.raises(ValueError):
        store.bootstrap("another", "strong-other-password")
    member = store.create_member(
        owner, "member", "strong-member-password", "member", jellyfin_user_id="def"
    )
    session = store.login(
        "member", "strong-member-password", device_id="phone", now=100
    )
    assert store.resolve(session["access_token"], now=101).user_id == member.user_id
    assert store.resolve(session["access_token"], now=101).jellyfin_user_id == "def"
    assert store.resolve(session["access_token"], now=999999) is None
    with pytest.raises(PermissionError):
        store.revoke(member, "non-owned-session")
    store.revoke(member, session["id"])
    assert store.resolve(session["access_token"], now=102) is None
    assert b"strong-member-password" not in (tmp_path / "db.sqlite").read_bytes()
    with pytest.raises(PermissionError):
        store.login("member", "wrong-password", device_id="phone", now=200)


def test_login_rate_limit_survives_store_restart(tmp_path):
    from backend.app.auth import AuthStore

    path = tmp_path / "db.sqlite"
    store = AuthStore(path)
    store.bootstrap("owner", "strong-owner-password")
    for i in range(5):
        with pytest.raises(PermissionError):
            store.login("owner", "incorrect", device_id="phone", now=100 + i)
    with pytest.raises(PermissionError, match="temporarily"):
        AuthStore(path).login(
            "owner", "strong-owner-password", device_id="phone", now=110
        )
    assert store.login("owner", "strong-owner-password", device_id="phone", now=1000)[
        "access_token"
    ]


def test_member_session_never_gains_legacy_admin_access(tmp_path):
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from fastapi.testclient import TestClient

    path = tmp_path / "db.sqlite"
    store = AuthStore(path)
    owner = store.bootstrap("owner", "strong-owner-password")
    store.create_member(
        owner, "member", "strong-member-password", "member", jellyfin_user_id="abc"
    )
    with TestClient(
        create_app(Settings(path, "bootstrap-token-that-is-long-enough"))
    ) as client:
        response = client.post(
            "/api/v1/auth/login",
            json={
                "username": "member",
                "password": "strong-member-password",
                "device_id": "phone",
                "mode": "device",
            },
        )
        assert response.status_code == 200
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        assert client.get("/api/v1/auth/me", headers=headers).json()["role"] == "member"
        assert client.get("/api/v1/requests", headers=headers).status_code == 403
        assert client.get("/api/requests", headers=headers).status_code == 403
        assert (
            client.get(
                "/api/requests",
                headers={"Authorization": "Bearer bootstrap-token-that-is-long-enough"},
            ).status_code
            == 401
        )


def test_web_cookie_is_http_only_and_logout_requires_csrf(tmp_path):
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from fastapi.testclient import TestClient

    path = tmp_path / "db.sqlite"
    AuthStore(path).bootstrap("owner", "strong-owner-password")
    with TestClient(
        create_app(Settings(path, "bootstrap-token-that-is-long-enough"))
    ) as c:
        login = c.post(
            "/api/v1/auth/login",
            json={
                "username": "owner",
                "password": "strong-owner-password",
                "device_id": "web",
            },
        )
        assert "access_token" not in login.json()
        assert "HttpOnly" in login.headers["set-cookie"]
        assert c.get("/api/v1/auth/me").json()["role"] == "admin"
        assert c.post("/api/v1/auth/logout").status_code == 403
        headers = {
            "Origin": "http://testserver",
            "X-CSRF-Token": login.json()["csrf_token"],
        }
        assert c.post("/api/v1/auth/logout", headers=headers).status_code == 200
        assert c.get("/api/v1/auth/me").status_code == 401
