"""Worker-driven snapshots. Engine files and playable media remain distinct facts."""

import asyncio
import json
import time
from .routers import legacy
from .tracking import status, select_queue, episode_status
from .subscriptions import media_key


async def reconcile_all(store):
    with store.transaction() as con:
        keys = [
            r[0]
            for r in con.execute(
                "SELECT DISTINCT media_key FROM subscriptions JOIN members ON members.id=subscriptions.user_id WHERE subscriptions.active=1 AND members.active=1"
            )
        ]
    kinds = {json.loads(k)["kind"] for k in keys}

    async def fetch(kind):
        try:
            return await legacy.engine_snapshot(kind)
        except Exception:
            return {"error": True}

    snapshots = dict(zip(kinds, await asyncio.gather(*(fetch(k) for k in kinds))))
    for encoded in keys:
        key = json.loads(encoded)
        data = snapshots[key["kind"]]
        snapshot = status("unknown", "暂时无法核对引擎状态")
        if not data.get("error"):
            id_field, queue_field = (
                ("tvdbId", "seriesId") if key["kind"] == "tv" else ("tmdbId", "movieId")
            )
            matches = [
                x
                for x in data["entities"]
                if str(x.get(id_field)) == key["external_id"]
            ]
            if not matches:
                snapshot = status("removed")
            elif len(matches) == 1:
                record = matches[0]
                queue = [x for x in data["queue"] if x.get(queue_field) == record["id"]]
                count = (
                    (record.get("statistics") or {}).get("episodeFileCount", 0)
                    if key["kind"] == "tv"
                    else int(bool(record.get("hasFile")))
                )
                snapshot = (
                    select_queue(queue)
                    if queue
                    else (
                        status("unknown", "下载队列暂时不可用")
                        if data.get("queue_error")
                        else (
                            status(
                                "on_disk", "引擎已记录文件；播放状态需在成员媒体库确认"
                            )
                            if count
                            else status(
                                "monitoring"
                                if record.get("monitored")
                                else "unmonitored"
                            )
                        )
                    )
                )
                snapshot = {**snapshot, "file_count": count, "queue_count": len(queue)}
        snapshot = {
            **snapshot,
            "engine_state": snapshot["state"],
            "downloaded": (
                snapshot["state"] in ("importing", "on_disk")
                if snapshot["state"] != "unknown"
                else None
            ),
            "imported": (
                bool(snapshot.get("file_count"))
                if snapshot["state"] != "unknown"
                else None
            ),
            "scanned": None,
            "playback_capability": "unknown",
        }
        payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        with store.transaction() as con:
            old = con.execute(
                "SELECT payload FROM tracking_snapshots WHERE media_key=?", (encoded,)
            ).fetchone()
            con.execute(
                "INSERT INTO tracking_snapshots VALUES(?,?,?) ON CONFLICT(media_key) DO UPDATE SET payload=excluded.payload,observed_at=excluded.observed_at",
                (encoded, payload, time.time()),
            )
            if old is None or old["payload"] != payload:
                for row in con.execute(
                    "SELECT user_id FROM subscriptions JOIN members ON members.id=user_id WHERE media_key=? AND subscriptions.active=1 AND members.active=1",
                    (encoded,),
                ):
                    store.event(con, row["user_id"], "media.state_changed", encoded)

    from .availability import refresh_availability

    await refresh_availability(store)


async def subscription_episodes(store, actor, subscription_id):
    from .auth import authorize_media
    from .engines.base import SubscriptionScope
    from .engines.sonarr import Sonarr

    with store.transaction() as con:
        actor = store.actor(con, actor)
        row = con.execute(
            "SELECT s.*,c.rating FROM subscriptions s JOIN media_catalog c USING(media_key) WHERE s.id=? AND s.user_id=? AND s.active=1",
            (subscription_id, actor.user_id),
        ).fetchone()
        if row is None:
            raise PermissionError("Subscription unavailable")
        authorize_media(actor, rating=row["rating"])
        key = json.loads(row["media_key"])
        intent = json.loads(row["scope"])
        if row["future_since"] is not None:
            intent["future_since"] = row["future_since"]
    if key["kind"] != "tv":
        return []
    snapshot = await legacy.engine_snapshot("tv")
    if snapshot.get("error"):
        raise ConnectionError("Engine unavailable")
    series = [
        x for x in snapshot["entities"] if str(x.get("tvdbId")) == key["external_id"]
    ]
    if len(series) != 1:
        return []
    id = series[0]["id"]
    episodes = await legacy.call("sonarr", "/api/v3/episode", params={"seriesId": id})
    scope = SubscriptionScope.from_intents([intent])
    adapter = Sonarr()
    result = []
    # Projection honors the member's scope; unknown order is never guessed.
    for ep in episodes:
        season, number = ep.get("seasonNumber"), ep.get("episodeNumber")
        selected = (
            (scope.all_regular and season and season > 0)
            or season in scope.seasons
            or (season, number) in scope.episodes
        )
        if scope.future:
            from datetime import datetime

            try:
                selected = (
                    selected
                    or datetime.fromisoformat(
                        ep.get("airDateUtc", "").replace("Z", "+00:00")
                    ).timestamp()
                    >= scope.future_since
                )
            except (ValueError, TypeError):
                pass
        if not selected:
            continue
        queue = [x for x in snapshot["queue"] if x.get("episodeId") == ep["id"]]
        result.append(
            {
                "season": season,
                "episode": number,
                "order": "aired",
                "title": ep.get("title", ""),
                "air_time_utc": ep.get("airDateUtc"),
                **episode_status(
                    ep, queue, "队列暂时不可用" if snapshot.get("queue_error") else None
                ),
            }
        )
    return result


class Maintenance:
    def __init__(self, store):
        self.store = store
        self.next_run = 0

    def tick(self, *, now=None):
        now = time.time() if now is None else now
        if now < self.next_run:
            return
        self.next_run = now + 60
        from .notifications import deliver_pending
        from .offline import OfflineStore

        from .transfers import refresh_transfers
        from .config import current_settings, Settings
        from .push import send_pending_push

        settings = current_settings.get() or Settings.from_env()

        async def bounded_reconcile():
            return await asyncio.wait_for(reconcile_all(self.store), timeout=45)

        results = {}
        for name, operation in (
            ("snapshots", lambda: asyncio.run(bounded_reconcile())),
            ("offline_cleanup", lambda: OfflineStore(self.store.path).cleanup()),
            ("transfers", lambda: refresh_transfers(settings)),
            ("notifications", lambda: deliver_pending(self.store)),
            ("push", lambda: send_pending_push(self.store)),
        ):
            try:
                operation()
                results[name] = "completed"
            except Exception:
                results[name] = "unavailable"
        return results
