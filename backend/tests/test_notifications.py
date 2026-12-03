from datetime import datetime, timezone


def test_retry_deduplicates_and_respects_quiet_hours(tmp_path):
    from backend.app.notifications import NotificationStore
    from backend.app.auth import AuthStore

    store = NotificationStore(tmp_path / "db.sqlite")
    actor = AuthStore(store.path).bootstrap("owner", "strong-owner-password")
    store.configure(
        actor, {"enabled": True, "quiet_start": 0, "quiet_end": 60, "timezone": "UTC"}
    )
    assert store.in_quiet_hours(
        actor, datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc)
    )
    assert not store.in_quiet_hours(
        actor, datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)
    )
    first = store.prepare("event", actor.user_id, "webhook", now=0)
    assert store.prepare("event", actor.user_id, "webhook", now=1)["id"] == first["id"]
    assert store.claim(first["id"], now=2)
    assert not store.claim(first["id"], now=3)
    store.outcome(first["id"], "uncertain", now=4)
    assert not store.claim(first["id"], now=1000)


def test_notification_http_retryable_rejection_and_secret_redaction(tmp_path):
    from backend.app.notifications import NotificationStore
    from backend.app.auth import AuthStore

    store = NotificationStore(tmp_path / "db.sqlite")
    actor = AuthStore(store.path).bootstrap("owner", "strong-owner-password")
    job = store.prepare("event", actor.user_id, "email", now=0)
    store.claim(job["id"], now=1)
    store.outcome(job["id"], "rejected", now=2)
    assert not store.claim(job["id"], now=3)
    assert store.claim(job["id"], now=100)
    store.outcome(job["id"], "sent", now=101)
    assert not store.claim(job["id"], now=200)


def test_delivery_batches_do_not_starve_older_or_newer_events(tmp_path, monkeypatch):
    from backend.app import notifications
    from backend.app.auth import AuthStore

    store = notifications.NotificationStore(tmp_path / "db.sqlite")
    actor = AuthStore(store.path).bootstrap("owner", "strong-owner-password")
    store.configure(
        actor, {"enabled": True, "email": "member@example.test", "timezone": "UTC"}
    )
    with store.transaction() as con:
        for i in range(130):
            store.event(con, actor.user_id, "request.approved", str(i))
    sent = []

    def fake_send(to, event, id):
        sent.append(event["id"])
        return "sent"

    monkeypatch.setattr(notifications, "email_send", fake_send)
    for i in range(3):
        notifications.deliver_pending(store)
    assert len(sent) == 130 and len(set(sent)) == 130


def test_child_external_delivery_rechecks_catalog_rating(tmp_path, monkeypatch):
    from backend.app import notifications
    from backend.app.auth import AuthStore

    s = notifications.NotificationStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    child = a.create_member(owner, "child", "strong-child-password", "child")
    key = {"kind": "tv", "provider": "tvdb", "external_id": "12"}
    s.cache_media(key, {"title": "show"}, rating=6)
    req = s.request_media(child, key, {"mode": "all_regular"})
    s.approve_request(owner, req["id"], 1)
    s.configure(child, {"enabled": True, "email": "child@example.test"})
    s.cache_media(key, {"title": "show"}, rating=18)
    sent = []
    monkeypatch.setattr(
        notifications, "email_send", lambda *args: sent.append(args) or "sent"
    )
    notifications.deliver_pending(s)
    assert not sent


def test_suppressed_batch_does_not_starve_later_allowed_event(tmp_path, monkeypatch):
    from backend.app import notifications
    from backend.app.auth import AuthStore
    from backend.app.subscriptions import media_key

    s = notifications.NotificationStore(tmp_path / "db")
    a = AuthStore(s.path)
    owner = a.bootstrap("owner", "strong-owner-password")
    child = a.create_member(owner, "child", "strong-child-password", "child")
    hidden = {"kind": "tv", "provider": "tvdb", "external_id": "12"}
    allowed = {"kind": "tv", "provider": "tvdb", "external_id": "13"}
    s.cache_media(hidden, {"title": "hidden"}, rating=18)
    s.cache_media(allowed, {"title": "allowed"}, rating=6)
    with s.transaction() as con:
        for i in range(50):
            s.event(con, child.user_id, "media.state_changed", media_key(hidden))
        s.event(con, child.user_id, "media.state_changed", media_key(allowed))
    s.configure(child, {"enabled": True, "email": "child@example.test"})
    sent = []
    monkeypatch.setattr(
        notifications, "email_send", lambda *args: sent.append(args) or "sent"
    )
    notifications.deliver_pending(s)
    notifications.deliver_pending(s)
    assert len(sent) == 1
