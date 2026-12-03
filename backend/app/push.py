"""Explicit opt-in, per-device delivery of generic family notifications."""

import json
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
from .auth import AuthStore

DEFAULT_ORIGINS = [
    "https://fcm.googleapis.com",
    "https://updates.push.services.mozilla.com",
    "https://web.push.apple.com",
]
TITLE = "幕间"
BODY = "家庭影院有新通知，请登录查看。"


def capabilities():
    def enabled(name, *required):
        return os.getenv(name, "").lower() == "true" and all(
            os.getenv(k) for k in required
        )

    web = enabled(
        "CINEMA_WEB_PUSH_ENABLED",
        "CINEMA_VAPID_PRIVATE_KEY",
        "CINEMA_VAPID_PUBLIC_KEY",
        "CINEMA_VAPID_SUBJECT",
    )
    return {
        "web_enabled": web,
        "native_enabled": enabled(
            "CINEMA_EXPO_PUSH_ENABLED", "CINEMA_EXPO_ACCESS_TOKEN"
        ),
        "vapid_public_key": os.getenv("CINEMA_VAPID_PUBLIC_KEY") if web else None,
    }


def validate_endpoint(endpoint):
    url = urlsplit(endpoint)
    origins = (
        json.loads(os.environ["CINEMA_WEB_PUSH_ORIGINS"])
        if "CINEMA_WEB_PUSH_ORIGINS" in os.environ
        else DEFAULT_ORIGINS
    )
    if (
        url.scheme != "https"
        or url.username is not None
        or url.password is not None
        or url.fragment
        or any(ord(c) <= 32 or c == chr(92) for c in endpoint)
        or "https://" + url.netloc not in origins
    ):
        raise ValueError("Push 服务地址无效")


def classify(status):
    if 200 <= status < 300:
        return "sent"
    if status == 410:
        return "gone"
    if status == 429:
        return "rejected"
    return "failed" if status < 500 else "uncertain"


def transmit(kind, target):
    if kind == "native":
        response = httpx.post(
            "https://exp.host/--/api/v2/push/send",
            headers={
                "Authorization": "Bearer " + os.environ["CINEMA_EXPO_ACCESS_TOKEN"]
            },
            json={"to": target["token"], "title": TITLE, "body": BODY},
            timeout=10,
            follow_redirects=False,
        )
        result = classify(response.status_code)
        if result != "sent":
            return result
        ticket = response.json()["data"]
        if ticket["status"] == "ok":
            return "sent"
        return {"DeviceNotRegistered": "gone", "MessageRateExceeded": "rejected"}.get(
            ticket.get("details", {}).get("error"), "failed"
        )
    from pywebpush import webpush, WebPushException
    from requests import Session

    class DirectSession(Session):
        def request(self, *args, **kwargs):
            kwargs["allow_redirects"] = False
            return super().request(*args, **kwargs)

    validate_endpoint(target["endpoint"])
    with DirectSession() as session:
        try:
            response = webpush(
                subscription_info=target,
                data="{}",
                vapid_private_key=os.environ["CINEMA_VAPID_PRIVATE_KEY"],
                vapid_claims={"sub": os.environ["CINEMA_VAPID_SUBJECT"]},
                requests_session=session,
                timeout=10,
            )
        except WebPushException as exc:
            if exc.response is None:
                raise
            response = exc.response
    return classify(response.status_code)


def send_pending_push(store, *, now=None):
    now = time.time() if now is None else now
    flags = capabilities()
    for kind, table in (("native", "push_devices"), ("web", "web_push_devices")):
        if not flags[kind + "_enabled"]:
            continue
        with store.transaction() as con:
            devices = con.execute(
                f"SELECT m.*,p.device_id,p.token_cipher,p.updated_at FROM {table} p JOIN members m ON m.id=p.user_id WHERE m.active=1"
            ).fetchall()
        for row in devices:
            actor = AuthStore.principal(row)
            device = row["device_id"]
            channel = f"{kind}:{device}"
            try:
                if not store.settings_for(actor).get(
                    "enabled", True
                ) or store.in_quiet_hours(
                    actor, datetime.fromtimestamp(now, timezone.utc)
                ):
                    continue
            except PermissionError:
                continue
            with store.transaction() as con:
                events = con.execute(
                    """SELECT e.* FROM family_events e LEFT JOIN notification_deliveries d ON
                    e.id=d.event_id AND e.recipient_id=d.recipient_id AND d.channel=? WHERE e.recipient_id=? AND e.created_at>=?
                    AND (d.id IS NULL OR (d.state IN ('pending','retry_wait') AND d.next_retry_at<=?)) ORDER BY sequence LIMIT 50""",
                    (channel, actor.user_id, row["updated_at"], now),
                ).fetchall()
            for event in events:
                delivery = store.prepare(event["id"], actor.user_id, channel, now=now)
                with store.transaction() as con:
                    registered = con.execute(
                        f"SELECT 1 FROM {table} WHERE user_id=? AND device_id=? AND token_cipher=?",
                        (actor.user_id, device, row["token_cipher"]),
                    ).fetchone()
                    if not registered:
                        break
                    try:
                        current = store.actor(con, actor)
                    except PermissionError:
                        break
                    if not store.event_visible(con, current, event):
                        con.execute(
                            "UPDATE notification_deliveries SET state='suppressed' WHERE id=? AND state IN ('pending','retry_wait')",
                            (delivery["id"],),
                        )
                        continue
                if not store.claim(delivery["id"], now=now):
                    continue
                try:
                    result = transmit(kind, store.decrypt(row["token_cipher"]))
                except Exception:
                    result = "uncertain"
                if result == "gone":
                    with store.transaction() as con:
                        con.execute(
                            f"DELETE FROM {table} WHERE user_id=? AND device_id=? AND token_cipher=?",
                            (actor.user_id, device, row["token_cipher"]),
                        )
                    result = "failed"
                store.outcome(delivery["id"], result, now=now)
