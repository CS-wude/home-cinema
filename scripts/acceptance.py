#!/usr/bin/env python3
"""Run after deployment. Read-only unless --submit is explicitly supplied.
Does not claim device decoding/TV playback based on an HTTP stream check.
"""
import argparse
import hashlib
import json
import os
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def evaluate_readiness(data):
    engines = data.get("engines", [])
    return bool(engines) and all(
        not e.get("error")
        and e.get("checks")
        and all(c.get("ready") for c in e["checks"])
        for e in engines
    )


def stream_probe(base, token, item_id):
    # Only a configured server URL is used. Never follow a media redirect with server credentials.
    with httpx.stream(
        "GET",
        base.rstrip("/") + "/Videos/" + item_id + "/stream",
        params={"static": "true"},
        headers={"X-Emby-Token": token, "Range": "bytes=0-1023"},
        timeout=20,
        follow_redirects=False,
    ) as response:
        if response.status_code not in (200, 206):
            return {"passed": False, "http_status": response.status_code}
        chunk = next(response.iter_bytes(chunk_size=1024), b"")
        media_type = response.headers.get("content-type", "").split(";")[0]
        return {
            "passed": bool(chunk)
            and media_type.startswith(("video/", "audio/", "application/octet-stream")),
            "sample_bytes": len(chunk),
            "sample_sha256": hashlib.sha256(chunk).hexdigest(),
            "content_type": media_type,
        }


def run(args):
    token = os.getenv("CINEMA_ACCESS_TOKEN", "")
    if not token:
        raise ValueError(
            "CINEMA_ACCESS_TOKEN must be a current device access token; bootstrap tokens are not accepted after initialization"
        )
    report = {
        "mode": "real-services",
        "device_decode": "not_run",
        "checks": [],
        "complete_chain": False,
    }

    def record(name, passed, detail=None):
        report["checks"].append(
            {"name": name, "passed": bool(passed), "detail": detail}
        )

    with httpx.Client(
        base_url=args.base.rstrip("/"),
        headers={"Authorization": "Bearer " + token},
        timeout=35,
        follow_redirects=False,
    ) as client:

        def get(path, **params):
            response = client.get("/api/v1/" + path, params=params)
            if response.status_code != 200:
                raise ValueError(
                    "Platform API request failed with HTTP " + str(response.status_code)
                )
            return response.json()

        actor = get("auth/me")
        record("member_session", bool(actor.get("user_id")))
        found = get("family/search", q=args.query, kind=args.kind)
        record("metadata_search", bool(found))
        if actor.get("role") != "child":
            resources = get("sources/search", q=args.query)
            record(
                "configured_source_search",
                bool(resources["items"]),
                {"partial": resources["partial"], "count": len(resources["items"])},
            )
        if args.submit:
            if not args.external_id:
                raise ValueError("--submit requires --external-id")
            body = {
                "media_key": {
                    "kind": args.kind,
                    "provider": "tvdb" if args.kind == "tv" else "tmdb",
                    "external_id": str(args.external_id),
                },
                "scope": {"mode": "all_regular"},
            }
            if args.policy_id:
                body["policy_id"] = args.policy_id
            response = client.post("/api/v1/family/requests", json=body)
            record("personal_request", response.status_code == 200)
            if response.status_code != 200:
                return report
            record(
                "approval_state",
                response.json().get("status") == "approved",
                {"state": response.json().get("status")},
            )
        if args.external_id:
            deadline = time.monotonic() + args.wait
            match = None
            states = []
            while True:
                values = get("family/tracking")
                match = next(
                    (
                        x
                        for x in values
                        if x["media_key"]["kind"] == args.kind
                        and x["media_key"]["external_id"] == str(args.external_id)
                    ),
                    None,
                )
                if match:
                    if not states or states[-1] != match["state"]:
                        states.append(match["state"])
                    if match.get("scanned") is True:
                        break
                if time.monotonic() >= deadline:
                    break
                time.sleep(min(5, max(0, deadline - time.monotonic())))
            record(
                "engine_file_present",
                bool(match and match.get("imported")),
                {"observed_states": states},
            )
            record(
                "member_library_exact_identity", bool(match and match.get("scanned"))
            )
            if match and match.get("media_item_id") and args.probe_stream:
                item = match["media_item_id"]
                if match.get("media_kind") == "Series":
                    episodes = get("family/library/" + item + "/episodes")
                    item = episodes[0]["id"] if episodes else None
                if item:
                    # This explicitly requested probe creates and revokes a short-lived platform session.
                    response = client.post(
                        "/api/v1/playback/sessions",
                        json={"item_id": item, "device_id": args.device_id},
                    )
                    record(
                        "controlled_playback_negotiation", response.status_code == 201
                    )
                    if response.status_code == 201:
                        session = response.json()
                        try:
                            with client.stream(
                                "GET",
                                session["manifest_path"],
                                headers={"Range": "bytes=0-1023"},
                            ) as stream:
                                sample = next(stream.iter_bytes(1024), b"")
                                record(
                                    "platform_stream_bytes",
                                    stream.status_code in (200, 206) and bool(sample),
                                    {
                                        "sample_bytes": len(sample),
                                        "mode": session["mode"],
                                    },
                                )
                        finally:
                            client.delete("/api/v1/playback/sessions/" + session["id"])
    report["note"] = (
        "Read-only except explicit --submit or --probe-stream. Device decode, track switching, weak network, restart recovery and signatures require documented acceptance; never inferred from HTTP bytes."
    )
    return report


def main():
    load_dotenv(ROOT / ".env")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", default="http://127.0.0.1:8262")
    p.add_argument("--query", required=True)
    p.add_argument("--kind", choices=["tv", "movie"], default="movie")
    p.add_argument("--external-id", type=int)
    p.add_argument(
        "--submit",
        action="store_true",
        help="May create real downloads; use authorized media only",
    )
    p.add_argument("--policy-id")
    p.add_argument("--device-id", default="acceptance-probe")
    p.add_argument(
        "--wait", type=int, default=0, choices=range(0, 1801), metavar="0..1800"
    )
    p.add_argument("--probe-stream", action="store_true")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        p.error("output already exists; choose a new report file")
    try:
        report = run(args)
    except (ValueError, httpx.HTTPError, KeyError) as exc:
        # No upstream body, URL, password, query token or auth header is persisted.
        report = {
            "mode": "real-services",
            "complete_chain": False,
            "error_type": type(exc).__name__,
        }
    with args.output.open("x") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    raise SystemExit(
        0 if report.get("checks") and all(x["passed"] for x in report["checks"]) else 1
    )


if __name__ == "__main__":
    main()
