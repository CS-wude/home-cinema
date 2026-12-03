"""Durable notification intent. Ambiguous sends are never blindly retried."""

import json
import os
import re
import smtplib
import ssl
import time
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import httpx
from .source_store import SourceStore


class NotificationStore(SourceStore):
    def event_visible(self, con, actor, event):
        from .auth import authorize_media

        if actor.role != "child":
            return True
        aggregate = event["aggregate_id"]
        row = con.execute(
            "SELECT rating FROM media_catalog WHERE media_key=?", (aggregate,)
        ).fetchone()
        if row is None:
            row = con.execute(
                "SELECT c.rating FROM media_requests r JOIN media_catalog c USING(media_key) WHERE r.id=?",
                (aggregate,),
            ).fetchone()
        if row is None:
            grant = con.execute(
                "SELECT policy_revision,state FROM offline_grants WHERE id=? AND user_id=?",
                (aggregate, actor.user_id),
            ).fetchone()
            return bool(
                grant
                and grant["policy_revision"] == actor.policy_revision
                and grant["state"] == "ready"
            )
        try:
            authorize_media(actor, rating=row["rating"])
        except PermissionError:
            return False
        return True

    def configure(self, principal, settings):
        allowed = {
            "enabled",
            "email",
            "webhook",
            "quiet_start",
            "quiet_end",
            "timezone",
        }
        if set(settings) - allowed:
            raise ValueError("Unknown notification preference")
        with self.transaction() as con:
            actor = self.actor(con, principal)
            row = con.execute(
                "SELECT settings FROM notification_preferences WHERE user_id=?",
                (actor.user_id,),
            ).fetchone()
            value = {**(self.decrypt(row["settings"]) if row else {}), **settings}
            ZoneInfo(value.get("timezone", "UTC"))
            for key in ("quiet_start", "quiet_end"):
                if value.get(key) is not None and (
                    type(value[key]) != int or not 0 <= value[key] < 1440
                ):
                    raise ValueError("Invalid quiet interval")
            email = value.get("email", "")
            if email and (
                len(email) > 254
                or not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", email)
            ):
                raise ValueError("Invalid email")
            webhook = value.get("webhook", "")
            if webhook:
                u = urlsplit(webhook)
                origins = json.loads(os.getenv("CINEMA_WEBHOOK_ORIGINS", "[]"))
                if (
                    u.scheme != "https"
                    or u.username
                    or u.password
                    or u.fragment
                    or u.scheme + "://" + u.netloc not in origins
                ):
                    raise ValueError("Webhook origin not enabled by administrator")
            con.execute(
                "INSERT INTO notification_preferences VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET settings=excluded.settings",
                (actor.user_id, self.encrypt(value)),
            )
            return {
                "enabled": value.get("enabled", True),
                "quiet_start": value.get("quiet_start"),
                "quiet_end": value.get("quiet_end"),
                "timezone": value.get("timezone", "UTC"),
                "email_configured": bool(email),
                "webhook_configured": bool(webhook),
            }

    def settings_for(self, principal):
        with self.transaction() as con:
            actor = self.actor(con, principal)
            row = con.execute(
                "SELECT settings FROM notification_preferences WHERE user_id=?",
                (actor.user_id,),
            ).fetchone()
            return self.decrypt(row["settings"]) if row else {}

    def in_quiet_hours(self, principal, now):
        settings = self.settings_for(principal)
        start, end = settings.get("quiet_start"), settings.get("quiet_end")
        if start is None or end is None or start == end:
            return False
        if now.tzinfo is None:
            raise ValueError("Aware timestamp required")
        local = now.astimezone(ZoneInfo(settings.get("timezone", "UTC")))
        minute = local.hour * 60 + local.minute
        return start <= minute < end if start < end else minute >= start or minute < end

    def prepare(self, event_id, recipient_id, channel, *, now=None):
        now = time.time() if now is None else now
        if channel not in ("email", "webhook") and not re.fullmatch(
            r"(native|web):[a-zA-Z0-9_-]{1,200}", channel
        ):
            raise ValueError("Unsupported notification channel")
        with self.transaction() as con:
            con.execute(
                "INSERT OR IGNORE INTO notification_deliveries(id,event_id,recipient_id,channel,state,next_retry_at) VALUES(?,?,?,?, 'pending',?)",
                (uuid.uuid4().hex, event_id, recipient_id, channel, now),
            )
            return dict(
                con.execute(
                    "SELECT * FROM notification_deliveries WHERE event_id=? AND recipient_id=? AND channel=?",
                    (event_id, recipient_id, channel),
                ).fetchone()
            )

    def claim(self, id, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            return bool(
                con.execute(
                    "UPDATE notification_deliveries SET state='sending',attempts=attempts+1 WHERE id=? AND state IN ('pending','retry_wait') AND next_retry_at<=? AND attempts<5",
                    (id, now),
                ).rowcount
            )

    def outcome(self, id, state, *, now=None):
        now = time.time() if now is None else now
        if state not in ("sent", "uncertain", "rejected", "failed"):
            raise ValueError("Unknown delivery result")
        with self.transaction() as con:
            row = con.execute(
                "SELECT * FROM notification_deliveries WHERE id=?", (id,)
            ).fetchone()
            if row and row["state"] == "sending":
                next_state = (
                    "retry_wait"
                    if state == "rejected" and row["attempts"] < 5
                    else ("failed" if state == "rejected" else state)
                )
                con.execute(
                    "UPDATE notification_deliveries SET state=?,next_retry_at=? WHERE id=?",
                    (next_state, now + min(300, 2 ** row["attempts"] * 5), id),
                )


def webhook_send(url, event, id):
    with httpx.Client(timeout=10, follow_redirects=False) as client:
        response = client.post(url, json=event, headers={"Idempotency-Key": id})
    if 200 <= response.status_code < 300:
        return "sent"
    if response.status_code in (408, 429):
        return "rejected"
    if 400 <= response.status_code < 500 or 300 <= response.status_code < 400:
        return "failed"
    return "uncertain"


def email_send(to, event, id):
    sender = os.getenv("CINEMA_SMTP_FROM", "")
    if not sender or any(c in sender for c in "\r\n"):
        return "failed"
    host = os.getenv("CINEMA_SMTP_HOST", "")
    port = int(os.getenv("CINEMA_SMTP_PORT", "587"))
    if not host or port not in (465, 587):
        return "failed"
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = "幕间：家庭影院状态更新"
    message["Message-ID"] = f"<{id}@home-cinema.local>"
    message.set_content("事件：" + event["kind"] + "\n请在私人影院中登录查看详情。")
    context = ssl.create_default_context()
    if port == 465:
        client = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
    else:
        client = smtplib.SMTP(host, port, timeout=10)
        client.starttls(context=context)
    with client:
        username = os.getenv("CINEMA_SMTP_USERNAME", "")
        if username:
            client.login(username, os.getenv("CINEMA_SMTP_PASSWORD", ""))
        client.send_message(message)
    return "sent"


def deliver_pending(store, *, now=None):
    from .auth import AuthStore

    now = time.time() if now is None else now
    with store.transaction() as con:
        members = [
            dict(row)
            for row in con.execute(
                "SELECT members.* FROM members JOIN notification_preferences ON notification_preferences.user_id=members.id WHERE active=1"
            )
        ]
    for member in members:
        actor = AuthStore.principal(member)
        settings = store.settings_for(actor)
        if not settings.get("enabled", True) or store.in_quiet_hours(
            actor, datetime.fromtimestamp(now, timezone.utc)
        ):
            continue
        for channel, target in (
            ("email", settings.get("email")),
            ("webhook", settings.get("webhook")),
        ):
            if not target:
                continue
            with store.transaction() as con:
                records = [
                    dict(row)
                    for row in con.execute(
                        "SELECT e.* FROM family_events e LEFT JOIN notification_deliveries d ON d.event_id=e.id AND d.recipient_id=e.recipient_id AND d.channel=? WHERE e.recipient_id=? AND (d.id IS NULL OR (d.state IN ('pending','retry_wait') AND d.next_retry_at<=?)) ORDER BY e.sequence LIMIT 50",
                        (channel, actor.user_id, now),
                    )
                ]
            for row in records:
                with store.transaction() as con:
                    current = store.actor(con, actor)
                    visible = store.event_visible(con, current, row)
                if not visible:
                    delivery = store.prepare(row["id"], actor.user_id, channel, now=now)
                    with store.transaction() as con:
                        con.execute(
                            "UPDATE notification_deliveries SET state='suppressed' WHERE id=? AND state IN ('pending','retry_wait')",
                            (delivery["id"],),
                        )
                    continue
                event = {"id": row["id"], "kind": row["kind"]}
                delivery = store.prepare(row["id"], actor.user_id, channel, now=now)
                if not store.claim(delivery["id"], now=now):
                    continue
                try:
                    result = (
                        webhook_send(target, event, delivery["id"])
                        if channel == "webhook"
                        else email_send(target, event, delivery["id"])
                    )
                except smtplib.SMTPResponseException as exc:
                    result = "rejected" if 400 <= exc.smtp_code < 500 else "failed"
                except (httpx.HTTPError, OSError, smtplib.SMTPException):
                    result = "uncertain"
                store.outcome(delivery["id"], result, now=now)
