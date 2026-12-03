"""Background, exact-provider projections of each member's authorized library."""

import asyncio, json, time
from .auth import AuthStore, authorize_media, stored_jellyfin_id
from .routers import legacy
from . import playback


async def personal_index(actor):
    items = []
    seen = set()
    for page in range(10):
        data = await legacy.call(
            "jellyfin",
            f"/Users/{actor.jellyfin_user_id}/Items",
            params={
                "Recursive": "true",
                "IncludeItemTypes": "Movie,Series",
                "Fields": "ProviderIds",
                "StartIndex": len(items),
                "Limit": 200,
            },
        )
        batch = data.get("Items")
        if not isinstance(batch, list):
            raise ValueError("Invalid media index")
        ids = {item.get("Id") for item in batch}
        if batch and (None in ids or ids <= seen):
            raise ValueError("Media index pagination repeated")
        items.extend(batch)
        seen.update(ids)
        total = data.get("TotalRecordCount")
        if type(total) == int and total < len(items):
            raise ValueError("Invalid media index total")
        if type(total) == int:
            if len(items) >= total:
                return items, True
            if not batch:
                raise ValueError("Incomplete media index")
        elif len(batch) < 200:
            return items, True
    return items, False


async def refresh_availability(store):
    with store.transaction() as con:
        members = [
            dict(row)
            for row in con.execute(
                "SELECT DISTINCT m.* FROM members m JOIN subscriptions s ON s.user_id=m.id WHERE m.active=1 AND s.active=1"
            )
        ]
    semaphore = asyncio.Semaphore(4)

    async def one(member):
        mapping = stored_jellyfin_id(member["jellyfin_user_id"])
        with store.transaction() as con:
            if not mapping or AuthStore._mapping_in_use(con, mapping, member["id"]):
                return
            actor = AuthStore.principal(member, verified_mapping=mapping)
            rows = [
                dict(r)
                for r in con.execute(
                    "SELECT s.media_key,c.rating FROM subscriptions s JOIN media_catalog c USING(media_key) WHERE s.user_id=? AND s.active=1",
                    (actor.user_id,),
                )
            ]
        async with semaphore:
            try:
                items, complete = await personal_index(actor)
            except Exception:
                items = []
                complete = False
            for row in rows:
                try:
                    authorize_media(actor, rating=row["rating"])
                except PermissionError:
                    continue
                key = json.loads(row["media_key"])
                kind = "Series" if key["kind"] == "tv" else "Movie"
                matches = []
                for item in items:
                    if item.get("Type") != kind:
                        continue
                    provider = {
                        k.casefold(): str(int(str(v)))
                        for k, v in (item.get("ProviderIds") or {}).items()
                        if str(v).isdecimal()
                    }
                    if provider.get(key["provider"]) == key["external_id"]:
                        matches.append(item)
                result = {
                    "scanned": False if complete else None,
                    "playback_capability": "unavailable" if complete else "unknown",
                    "media_item_id": None,
                    "media_kind": kind,
                }
                if len(matches) > 1:
                    result.update(scanned=None, playback_capability="unknown")
                elif len(matches) == 1 and complete:
                    try:
                        item = await playback.entitled_item(
                            actor, matches[0]["Id"], allow_series=True
                        )
                        if item.get("Type") != kind:
                            raise ValueError("Media type changed")
                        result.update(
                            scanned=True,
                            playback_capability="eligible",
                            media_item_id=item["Id"],
                        )
                    except Exception:
                        result.update(scanned=None, playback_capability="unknown")
                payload = json.dumps(result, sort_keys=True)
                with store.transaction() as con:
                    current = con.execute(
                        "SELECT * FROM members WHERE id=? AND active=1 AND policy_revision=?",
                        (actor.user_id, actor.policy_revision),
                    ).fetchone()
                    if (
                        not current
                        or stored_jellyfin_id(current["jellyfin_user_id"]) != mapping
                        or AuthStore._mapping_in_use(con, mapping, actor.user_id)
                    ):
                        continue
                    old = con.execute(
                        "SELECT payload FROM media_availability WHERE user_id=? AND media_key=?",
                        (actor.user_id, row["media_key"]),
                    ).fetchone()
                    con.execute(
                        "INSERT INTO media_availability VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,media_key) DO UPDATE SET policy_revision=excluded.policy_revision,jellyfin_user_id=excluded.jellyfin_user_id,payload=excluded.payload,observed_at=excluded.observed_at",
                        (
                            actor.user_id,
                            row["media_key"],
                            actor.policy_revision,
                            mapping,
                            payload,
                            time.time(),
                        ),
                    )
                    if not old or old[0] != payload:
                        store.event(
                            con,
                            actor.user_id,
                            "media.availability_changed",
                            row["media_key"],
                        )

    await asyncio.gather(*(one(member) for member in members))
