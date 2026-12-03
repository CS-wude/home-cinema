#!/usr/bin/env python3
"""Start the local app explicitly; never opens a browser or media components."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    import uvicorn
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", type=Path, default=Path.cwd() / ".env")
    parser.add_argument("--web-root", type=Path)
    parser.add_argument("--api-only", action="store_true")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8262)
    args = parser.parse_args()
    load_dotenv(args.env)
    if len(os.getenv("CINEMA_TOKEN", "")) < 24:
        parser.error("Configure CINEMA_TOKEN before starting the app.")
    web = (
        args.web_root or Path(os.getenv("CINEMA_WEB_ROOT", str(ROOT / "frontend/dist")))
    ).resolve()
    if not args.api_only and not (web / "index.html").is_file():
        parser.error("Build frontend first or provide --web-root (or --api-only).")
    if web.is_dir():
        os.environ["CINEMA_WEB_ROOT"] = str(web)
    uvicorn.run("backend.app.main:app", host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
