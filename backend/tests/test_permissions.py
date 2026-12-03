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


def test_refresh_and_policy_changes_invalidate_credentials(tmp_path):
    from backend.app.auth import AuthStore

    repo = AuthStore(tmp_path / "db.sqlite")
    owner = repo.bootstrap("owner", "strong-owner-password")
    child = repo.create_member(owner, "child", "strong-child-password", "child")
    first = repo.login("child", "strong-child-password", device_id="phone", now=100)
    second = repo.refresh_device(first["refresh_token"], now=101)
    assert repo.resolve(first["access_token"], now=102) is None
    assert repo.resolve(second["access_token"], now=102) == child
    with pytest.raises(PermissionError):
        repo.refresh_device(first["refresh_token"], now=102)
    repo.update_member(owner, child.user_id, {"max_rating": 8}, child.policy_revision)
    assert repo.resolve(second["access_token"], now=103) is None
    with pytest.raises(PermissionError):
        repo.refresh_device(second["refresh_token"], now=103)


@pytest.fixture
def family_client(tmp_path):
    from fastapi.testclient import TestClient

    from backend.app.config import Settings
    from backend.app.main import create_app

    token = "bootstrap-token-that-is-long-enough"
    settings = Settings(tmp_path / "family.sqlite", token)
    with TestClient(create_app(settings)) as client:
        yield client, settings.database_path, {"Authorization": "Bearer " + token}


def sign_in(client, username="owner", password="strong-owner-password", mode="web"):
    response = client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": password,
            "device_id": "test",
            "mode": mode,
        },
    )
    assert response.status_code == 200
    return response.json()


def test_explicit_bootstrap_cookie_rotation_and_password_change(family_client):
    client, _, bootstrap = family_client
    credentials = {"username": "owner", "password": "strong-owner-password"}
    assert client.get("/api/v1/auth/status").json() == {"initialized": False}
    assert client.post("/api/v1/auth/bootstrap", json=credentials).status_code == 401
    first = client.post("/api/v1/auth/bootstrap", json=credentials, headers=bootstrap)
    assert first.status_code == 201
    assert first.json() == {"initialized": True}
    assert "set-cookie" not in first.headers
    assert (
        client.post(
            "/api/v1/auth/bootstrap", json=credentials, headers=bootstrap
        ).status_code
        == 409
    )
    session = sign_in(client)
    raw = client.cookies.get("cinema_session")
    assert (
        client.get("/api/v1/auth/me").headers["X-CSRF-Token"] == session["csrf_token"]
    )
    headers = {"Origin": "http://testserver", "X-CSRF-Token": session["csrf_token"]}
    assert (
        client.post(
            "/api/v1/auth/refresh", headers={**headers, "Origin": "http://other"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/auth/refresh", headers={"Origin": "http://testserver"}
        ).status_code
        == 403
    )
    renewed = client.post("/api/v1/auth/refresh", headers=headers)
    assert renewed.status_code == 200
    assert renewed.json()["id"] == session["id"]
    assert client.cookies.get("cinema_session") != raw
    assert "access_token" not in renewed.json()
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer " + client.cookies.get("cinema_session")},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/logout", headers={**headers, "Authorization": "Basic invalid"}
        ).status_code
        == 401
    )
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 403
    headers["X-CSRF-Token"] = renewed.json()["csrf_token"]
    body = {
        "current_password": credentials["password"],
        "new_password": "new-owner-password",
    }
    assert (
        client.post("/api/v1/auth/password", json=body, headers=headers).status_code
        == 204
    )
    assert client.get("/api/v1/auth/me").status_code == 401
    assert sign_in(client, password=body["new_password"])["csrf_token"]


def test_members_and_sessions_are_scoped_and_audited(family_client):
    from backend.app.auth import AuthStore

    client, path, _ = family_client
    repo = AuthStore(path)
    owner = repo.bootstrap("owner", "strong-owner-password")
    session = sign_in(client)
    headers = {"Origin": "http://testserver", "X-CSRF-Token": session["csrf_token"]}
    payload = {
        "username": "child",
        "password": "strong-child-password",
        "role": "child",
        "jellyfin_user_id": "child-library",
    }
    created = client.post("/api/v1/members", json=payload, headers=headers)
    assert created.status_code == 201
    child_id = created.json()["id"]
    assert created.json()["jellyfin_user_id"] == "child-library"
    assert (
        client.post(
            "/api/v1/members", json={**payload, "username": "other"}, headers=headers
        ).status_code
        == 409
    )
    rows = client.get("/api/v1/members").json()
    assert all("password_hash" not in row and "password" not in row for row in rows)
    device = sign_in(client, "child", "strong-child-password", "device")
    child_headers = {"Authorization": "Bearer " + device["access_token"]}
    assert client.get("/api/v1/members", headers=child_headers).status_code == 403
    assert (
        client.get("/api/v1/auth/sessions", headers=child_headers).json()[0]["id"]
        == device["id"]
    )
    assert (
        client.get(
            "/api/v1/auth/sessions",
            params={"userId": owner.user_id},
            headers=child_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/auth/sessions/{session['id']}", headers=child_headers
        ).status_code
        == 403
    )
    child_sessions = client.get(
        "/api/v1/auth/sessions", params={"userId": child_id}
    ).json()
    assert all(
        "token_hash" not in row and "refresh_hash" not in row for row in child_sessions
    )
    assert child_sessions[0]["id"] == device["id"]
    with repo.transaction() as con:
        assert con.execute(
            "SELECT action FROM identity_audit WHERE actor_id=? AND target_id=? AND action='session.list'",
            (owner.user_id, child_id),
        ).fetchone()
    assert (
        client.patch(
            f"/api/v1/members/{owner.user_id}",
            json={
                "policy_revision": owner.policy_revision,
                "active": False,
            },
            headers=headers,
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/members/{child_id}",
            json={
                "policy_revision": 1,
                "active": False,
            },
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/members/{child_id}",
            json={
                "policy_revision": 1,
                "active": True,
            },
            headers=headers,
        ).status_code
        == 409
    )
    assert client.get("/api/v1/auth/me", headers=child_headers).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": device["refresh_token"]}
        ).status_code
        == 401
    )


def test_device_refresh_is_single_use_under_concurrency(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from backend.app.auth import AuthStore

    repo = AuthStore(tmp_path / "db.sqlite")
    repo.bootstrap("owner", "strong-owner-password")
    original = repo.login("owner", "strong-owner-password", device_id="phone", now=100)
    barrier = Barrier(2)

    def rotate():
        barrier.wait()
        try:
            return repo.refresh_device(original["refresh_token"], now=101)
        except PermissionError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: rotate(), range(2)))
    (winner,) = [attempt for attempt in attempts if attempt]
    assert repo.resolve(winner["access_token"], now=102).role == "admin"
    assert repo.resolve(original["access_token"], now=102) is None


def test_legacy_cookie_session_upgrades_to_web_mode(tmp_path):
    import time

    from backend.app.auth import AuthStore, token_hash

    repo = AuthStore(tmp_path / "db.sqlite")
    owner = repo.bootstrap("owner", "strong-owner-password")
    old_cookie = "legacy-secret-fixture"
    with repo.transaction() as con:
        con.execute(
            "INSERT INTO sessions(id,user_id,token_hash,device_id,expires_at,policy_revision) VALUES(?,?,?,?,?,?)",
            ("old", owner.user_id, token_hash(old_cookie), "web", time.time() + 60, 1),
        )
    assert repo.resolve_session(old_cookie, mode="web")
    upgraded = repo.refresh_web(old_cookie)
    assert repo.resolve_session(old_cookie, mode="web") is None
    assert repo.resolve_session(upgraded["access_token"], mode="web")
    assert repo.resolve_session(upgraded["access_token"], mode="device") is None


def test_jellyfin_guid_aliases_conflict_and_storage_is_canonical(family_client):
    from backend.app.auth import AuthStore

    client, path, _ = family_client
    repo = AuthStore(path)
    owner = repo.bootstrap("owner", "strong-owner-password")
    legacy = repo.create_member(owner, "legacy", "strong-legacy-password", "member")
    target = repo.create_member(owner, "target", "strong-target-password", "member")
    guid = "d8c39474-d5d4-4670-81b9-ec03b61896f6"
    with repo.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            (guid.upper(), legacy.user_id),
        )

    session = sign_in(client)
    headers = {"Origin": "http://testserver", "X-CSRF-Token": session["csrf_token"]}
    alias = guid.replace("-", "")
    payload = {
        "username": "other",
        "password": "strong-other-password",
        "role": "member",
    }
    assert (
        client.post(
            "/api/v1/members",
            json={**payload, "jellyfin_user_id": alias},
            headers=headers,
        ).status_code
        == 409
    )
    url = f"/api/v1/members/{target.user_id}"
    policy = {"policy_revision": target.policy_revision}
    assert (
        client.patch(
            url, json={**policy, "jellyfin_user_id": alias.upper()}, headers=headers
        ).status_code
        == 409
    )
    for unsafe in ("../admin", "user?api_key=secret", "user/user"):
        assert (
            client.post(
                "/api/v1/members",
                json={**payload, "jellyfin_user_id": unsafe},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.patch(
                url, json={**policy, "jellyfin_user_id": unsafe}, headers=headers
            ).status_code
            == 422
        )

    created = client.post(
        "/api/v1/members",
        json={**payload, "jellyfin_user_id": "F74F283C-F217-4E33-A92C-C6CCDACF1857"},
        headers=headers,
    )
    assert created.status_code == 201
    assert created.json()["jellyfin_user_id"] == "f74f283cf2174e33a92cc6ccdacf1857"

    new_uuid = "037AF834-A67E-4D40-B403-3CD57F989E15"
    canonical = new_uuid.replace("-", "").lower()
    updated = client.patch(
        url, json={**policy, "jellyfin_user_id": new_uuid}, headers=headers
    )
    assert updated.status_code == 200
    assert updated.json()["jellyfin_user_id"] == canonical
    with repo.transaction() as con:
        assert (
            con.execute(
                "SELECT jellyfin_user_id FROM members WHERE id=?", (target.user_id,)
            ).fetchone()[0]
            == canonical
        )


def test_legacy_jellyfin_aliases_withhold_mapping_until_resolved(tmp_path):
    from backend.app.auth import AuthStore

    repo = AuthStore(tmp_path / "db.sqlite")
    owner = repo.bootstrap("owner", "strong-owner-password")
    first = repo.create_member(owner, "first", "strong-first-password", "member")
    second = repo.create_member(owner, "second", "strong-second-password", "member")
    guid = "d8c39474-d5d4-4670-81b9-ec03b61896f6"
    alias = guid.replace("-", "")
    a = repo.login("first", "strong-first-password", device_id="phone")["access_token"]
    b = repo.login("second", "strong-second-password", device_id="phone")[
        "access_token"
    ]
    with repo.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            (guid.upper(), first.user_id),
        )
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?", (alias, second.user_id)
        )
    assert repo.resolve(a).jellyfin_user_id is None
    assert repo.resolve(b).jellyfin_user_id is None

    repo.update_member(
        owner, second.user_id, {"jellyfin_user_id": None}, second.policy_revision
    )
    assert repo.resolve(a).jellyfin_user_id == alias
    assert repo.resolve(b) is None
    with repo.transaction() as con:
        con.execute(
            "UPDATE members SET jellyfin_user_id=? WHERE id=?",
            ("../unsafe", first.user_id),
        )
    assert repo.resolve(a).jellyfin_user_id is None
