import pytest
from backend.app.push import capabilities, validate_endpoint, classify


def test_disabled_by_default(monkeypatch):
    for key in ("CINEMA_WEB_PUSH_ENABLED", "CINEMA_EXPO_PUSH_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    assert capabilities() == {
        "native_enabled": False,
        "web_enabled": False,
        "vapid_public_key": None,
    }


@pytest.mark.parametrize(
    "url",
    [
        "http://fcm.googleapis.com/x",
        "https://other.test/x",
        "https://u@fcm.googleapis.com/x",
    ],
)
def test_endpoint(url):
    with pytest.raises(ValueError):
        validate_endpoint(url)


def test_transport_results():
    assert [classify(n) for n in (201, 410, 429, 502)] == [
        "sent",
        "gone",
        "rejected",
        "uncertain",
    ]


@pytest.mark.parametrize(
    "outcome,expected",
    [
        ("sent", "sent"),
        ("exception", "uncertain"),
        ("gone", "failed"),
        ("rejected", "failed"),
    ],
)
def test_device_delivery(tmp_path, monkeypatch, outcome, expected):
    from backend.app import push
    from backend.app.auth import AuthStore
    from backend.app.notifications import NotificationStore
    import time

    store = NotificationStore(tmp_path / "test.db")
    auth = AuthStore(store.path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    child = auth.create_member(owner, "child", "strong-child-password", "child")
    with store.transaction() as con:
        for actor, device in [(owner, "one"), (owner, "two"), (child, "kid")]:
            con.execute(
                "INSERT INTO push_devices VALUES(?,?,?,?,0)",
                (actor.user_id, device, "ios", store.encrypt({"token": device})),
            )
        for actor in (owner, child):
            store.event(con, actor.user_id, "test", "private")
    calls = []

    def transmit(kind, target):
        calls.append(target["token"])
        if outcome == "exception":
            raise TimeoutError()
        return outcome

    monkeypatch.setattr(push, "transmit", transmit)
    monkeypatch.setenv("CINEMA_EXPO_PUSH_ENABLED", "true")
    monkeypatch.setenv("CINEMA_EXPO_ACCESS_TOKEN", "mock")
    now = time.time()
    for i in range(7):
        push.send_pending_push(store, now=now + i * 1000)
    assert sorted(calls) == sorted(["one", "two"] * (5 if outcome == "rejected" else 1))
    with store.transaction() as con:
        states = sorted(
            r[0] for r in con.execute("SELECT state FROM notification_deliveries")
        )
        assert states == sorted([expected, expected, "suppressed"])
        assert con.execute("SELECT count(*) FROM push_devices").fetchone()[0] == (
            1 if outcome == "gone" else 3
        )


def test_web_registration_session_binding_and_revocation(tmp_path, monkeypatch):
    import base64
    from fastapi.testclient import TestClient
    from cryptography.hazmat.primitives.asymmetric.ec import (
        generate_private_key,
        SECP256R1,
    )
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore

    settings = Settings(tmp_path / "db", "bootstrap-token-long-enough-12345")
    app = create_app(settings)
    auth = AuthStore(settings.database_path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    session = auth.login("owner", "strong-owner-password", device_id="phone")
    headers = {"Authorization": "Bearer " + session["access_token"]}
    public = (
        generate_private_key(SECP256R1())
        .public_key()
        .public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    )
    encode = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
    payload = {
        "device_id": "laptop",
        "subscription": {
            "endpoint": "https://fcm.googleapis.com/mock-private",
            "keys": {"p256dh": encode(public), "auth": encode(bytes(16))},
        },
    }
    for name in ("PRIVATE_KEY", "PUBLIC_KEY", "SUBJECT"):
        monkeypatch.setenv("CINEMA_VAPID_" + name, "mock")
    monkeypatch.setenv("CINEMA_WEB_PUSH_ENABLED", "true")
    with TestClient(app) as client:
        assert (
            client.post("/api/v1/push/web", headers=headers, json=payload).status_code
            == 403
        )
        payload["device_id"] = "phone"
        assert client.post(
            "/api/v1/push/web", headers=headers, json=payload
        ).json() == {"id": "phone"}
        assert (
            client.delete("/api/v1/push/web/laptop", headers=headers).status_code == 403
        )
    with auth.transaction() as con:
        assert (
            "mock-private"
            not in con.execute("SELECT token_cipher FROM web_push_devices").fetchone()[
                0
            ]
        )
        con.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (owner.user_id,))
        assert con.execute("SELECT count(*) FROM web_push_devices").fetchone()[0] == 0


def test_expo_sender_uses_private_generic_message(monkeypatch):
    import httpx
    from backend.app import push

    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(
            200,
            json={
                "data": {"status": "error", "details": {"error": "DeviceNotRegistered"}}
            },
        )

    monkeypatch.setattr(push.httpx, "post", post)
    monkeypatch.setenv("CINEMA_EXPO_ACCESS_TOKEN", "mock")
    assert push.transmit("native", {"token": "ExpoPushToken[mock]"}) == "gone"
    url, options = calls[0]
    assert url == "https://exp.host/--/api/v2/push/send"
    assert options["json"] == {
        "to": "ExpoPushToken[mock]",
        "title": push.TITLE,
        "body": push.BODY,
    }
    assert options["follow_redirects"] is False


def test_web_sender_prohibits_redirects(monkeypatch):
    from backend.app import push
    from requests import Response
    from requests.sessions import Session
    import pywebpush

    monkeypatch.setenv("CINEMA_VAPID_PRIVATE_KEY", "mock")
    monkeypatch.setenv("CINEMA_VAPID_SUBJECT", "mailto:test@example.test")

    def request(self, method, url, **kwargs):
        assert kwargs["allow_redirects"] is False
        response = Response()
        response.status_code = 307
        return response

    def send(**kwargs):
        assert kwargs["data"] == "{}"
        return kwargs["requests_session"].post(kwargs["subscription_info"]["endpoint"])

    monkeypatch.setattr(Session, "request", request)
    monkeypatch.setattr(pywebpush, "webpush", send)
    assert (
        push.transmit("web", {"endpoint": "https://fcm.googleapis.com/mock"})
        == "failed"
    )


@pytest.fixture
def registered_client(tmp_path):
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.config import Settings
    from backend.app.auth import AuthStore
    from backend.app.notifications import NotificationStore

    settings = Settings(tmp_path / "db", "bootstrap-token-long-enough-12345")
    auth = AuthStore(settings.database_path)
    owner = auth.bootstrap("owner", "strong-owner-password")
    session = auth.login("owner", "strong-owner-password", device_id="phone")
    with TestClient(
        create_app(settings),
        headers={"Authorization": "Bearer " + session["access_token"]},
    ) as client:
        yield client, NotificationStore(auth.path), owner


def native_registration(client):
    return client.post(
        "/api/v1/devices/push",
        json={"device_id": "phone", "token": "ExpoPushToken[test]", "platform": "ios"},
    )


def test_registration_after_revocation(registered_client, monkeypatch):
    from backend.app.routers import offline

    client, store, actor = registered_client
    original = offline.device

    def revoke_after_check(request, expected):
        value = original(request, expected)
        with store.transaction() as con:
            con.execute(
                "UPDATE sessions SET revoked=1 WHERE id=?", (request.state.session_id,)
            )
        return value

    monkeypatch.setattr(offline, "device", revoke_after_check)
    assert native_registration(client).status_code == 403
    with store.transaction() as con:
        assert con.execute("SELECT count(*) FROM push_devices").fetchone()[0] == 0


def test_repeated_optin_preserves_queue(registered_client, monkeypatch):
    from backend.app import push

    client, store, owner = registered_client
    monkeypatch.setenv("CINEMA_EXPO_PUSH_ENABLED", "true")
    monkeypatch.setenv("CINEMA_EXPO_ACCESS_TOKEN", "mock")
    calls = []
    monkeypatch.setattr(push, "transmit", lambda *args: calls.append(args) or "sent")
    assert native_registration(client).is_success
    with store.transaction() as con:
        store.event(con, owner.user_id, "test", "private")
    assert native_registration(client).is_success
    push.send_pending_push(store)
    assert len(calls) == 1


def test_concurrent_policy_change_skips_only_one_device(registered_client, monkeypatch):
    from backend.app import push
    from backend.app.auth import AuthStore

    _, store, owner = registered_client
    member = AuthStore(store.path).create_member(
        owner, "member", "strong-member-password", "member"
    )
    with store.transaction() as con:
        for actor in (owner, member):
            con.execute(
                "INSERT INTO push_devices VALUES(?,?,?,?,0)",
                (
                    actor.user_id,
                    "phone",
                    "ios",
                    store.encrypt({"token": actor.user_id}),
                ),
            )
            store.event(con, actor.user_id, "test", "private")
    original = store.settings_for

    def change_policy(actor):
        if actor.user_id == owner.user_id:
            with store.transaction() as con:
                con.execute(
                    "UPDATE members SET policy_revision=policy_revision+1 WHERE id=?",
                    (actor.user_id,),
                )
        return original(actor)

    monkeypatch.setattr(store, "settings_for", change_policy)
    monkeypatch.setenv("CINEMA_EXPO_PUSH_ENABLED", "true")
    monkeypatch.setenv("CINEMA_EXPO_ACCESS_TOKEN", "mock")
    calls = []
    monkeypatch.setattr(
        push, "transmit", lambda kind, target: calls.append(target["token"]) or "sent"
    )
    push.send_pending_push(store)
    assert calls == [member.user_id]
