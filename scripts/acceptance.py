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
    token = os.getenv("CINEMA_TOKEN", "")
    if len(token) < 24:
        raise ValueError("CINEMA_TOKEN is missing or too short")
    report = {
        "mode": "real-services",
        "device_decode": "not_verified",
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
            r = client.get("/api/" + path, params=params)
            if r.status_code != 200:
                raise ValueError(
                    "API " + path.split("?")[0] + " returned HTTP " + str(r.status_code)
                )
            return r.json()

        services = get("services")
        record(
            "services",
            all(s["status"] == "ready" for s in services),
            [{"id": s["id"], "status": s["status"]} for s in services],
        )
        ready = get("readiness")
        record("configuration", evaluate_readiness(ready))
        found = get("discover", q=args.query, kind=args.kind)
        record(
            "metadata_search",
            not found["titles"]["error"] and bool(found["titles"]["items"]),
        )
        resources = get("resources", q=args.query)
        record("source_search", bool(resources), {"count": len(resources)})
        if args.submit:
            if not args.external_id or not args.profile or not args.folder:
                raise ValueError(
                    "--submit requires --external-id, --profile and --folder"
                )
            response = client.post(
                "/api/requests",
                json={
                    "kind": args.kind,
                    "external_id": args.external_id,
                    "quality_profile_id": args.profile,
                    "root_folder": args.folder,
                },
            )
            record("request_submit", response.status_code == 200)
            if response.status_code != 200:
                return report
        if args.external_id:
            deadline = time.monotonic() + args.wait
            states = []
            match = None
            while True:
                tracked = get("tracking")
                match = next(
                    (
                        x
                        for x in tracked
                        if x["kind"] == args.kind
                        and x["external_id"] == args.external_id
                    ),
                    None,
                )
                if match:
                    state = match["state"]
                    if not states or states[-1] != state:
                        states.append(state)
                    if match.get("file_count", 0) and match["file_count"] > 0:
                        break
                if time.monotonic() >= deadline:
                    break
                time.sleep(min(5, max(0, deadline - time.monotonic())))
            record(
                "engine_file_present",
                match is not None and bool(match.get("file_count")),
                {"observed_states": states},
            )
            media = get("library", q=args.query)
            provider = "Tvdb" if args.kind == "tv" else "Tmdb"
            local = next(
                (
                    x
                    for x in media
                    if x.get("provider_ids", {}).get(provider) == str(args.external_id)
                ),
                None,
            )
            record("library_identity", local is not None)
            if local and args.probe_stream:
                item_id = local["id"]
                if local.get("kind") == "Series":
                    episodes = get("library/" + item_id + "/episodes")
                    item_id = episodes[0]["id"] if episodes else ""
                probe = (
                    stream_probe(
                        os.getenv("JELLYFIN_URL", ""),
                        os.getenv("JELLYFIN_API_KEY", ""),
                        item_id,
                    )
                    if item_id
                    else {"passed": False}
                )
                record("media_stream_bytes", probe["passed"], probe)
        report["complete_chain"] = False
        report["note"] = (
            "Device decoding, audio/subtitles, seek and restart recovery require the documented manual acceptance. This script alone never marks the complete chain passed."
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
    p.add_argument("--profile", type=int)
    p.add_argument("--folder")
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
