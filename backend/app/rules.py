"""Household release selection policies."""

import hashlib
import json


def policy_digest(policy):
    canonical = json.dumps(
        policy, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def terms(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return set()
    return {
        item.strip().casefold()
        for item in value
        if isinstance(item, str) and item.strip()
    }


def candidate_matches(policy, candidate):
    size = candidate.get("size")
    low, high = policy.get("min_size"), policy.get("max_size")
    if low is not None or high is not None:
        if type(size) is not int or size < 0:
            return False
        if low is not None and size < low or high is not None and size > high:
            return False
    for field in ("languages", "subtitle_languages"):
        if not terms(policy.get(field)) <= terms(candidate.get(field)):
            return False
    allowed = terms(policy.get("resolutions"))
    return not allowed or bool(allowed & terms(candidate.get("resolution")))


def read_policy(con, policy_id):
    row = con.execute(
        "SELECT * FROM quality_policies WHERE id=?", (policy_id,)
    ).fetchone()
    if not row:
        raise ValueError("Unknown policy")
    return dict(
        json.loads(row["definition"]),
        id=row["id"],
        revision=row["revision"],
        enabled=bool(row["enabled"]),
    )


def active_policy(con, policy_id, kind=None):
    policy = read_policy(con, policy_id)
    if not policy["enabled"] or kind and policy["kind"] != kind:
        raise ValueError("Policy unavailable")
    return policy


def validate_candidate_policy(con, public):
    if public.get("policy_id"):
        current = active_policy(con, public["policy_id"])
        if policy_digest(current) != public.get("policy_digest"):
            raise ValueError("Candidate policy changed")


async def profile_available(policy):
    from .engines.radarr import Radarr
    from .engines.sonarr import Sonarr

    engine = Sonarr() if policy["kind"] == "tv" else Radarr()
    try:
        profiles = await engine.api("/qualityprofile")
        return any(row["id"] == policy["quality_profile_id"] for row in profiles)
    except Exception as exc:
        raise ConnectionError("Quality profile lookup failed") from exc
